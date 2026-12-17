"""Launcher service: the only process that talks to Docker.

Workers send it a RunSpec over a Unix socket; it checks the spec against the policy (launcher.validate), starts the
run container with fixed limits and hardening, and streams the container's output back as JSON lines. Workers never
mount the Docker socket, so a compromised worker cannot start arbitrary containers.

    LAUNCHER_SOCKET=/run/unitool/launcher.sock LAUNCHER_TOKEN=... RUNNER_IMAGE=... \\
    LAUNCHER_ALLOWED_ROOTS=/data/conversations:/data/run-config:/app/playbooks:/data/repos \\
    python -m platform_api.launcher_service
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import threading
from collections.abc import Iterator
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse

from platform_api.launcher import DockerLauncher, LaunchRefused, Policy, RunProcess, RunSpec
from platform_api.observability import configure_logging

log = logging.getLogger("platform.launcher")


def policy_from_env() -> Policy:
    roots = tuple(Path(p) for p in os.environ.get("LAUNCHER_ALLOWED_ROOTS", "").split(":") if p)
    if not roots:
        raise RuntimeError("LAUNCHER_ALLOWED_ROOTS is required")
    return Policy(image=os.environ["RUNNER_IMAGE"], allowed_roots=roots,
                  network=os.environ.get("RUNNER_NETWORK", "unitool-runs"), user=os.environ.get("RUNNER_USER", ""),
                  memory=os.environ.get("RUNNER_MEMORY", "2g"), cpus=os.environ.get("RUNNER_CPUS", "2"))


def create_app(policy: Policy, token: str) -> FastAPI:
    if len(token) < 32:
        raise RuntimeError("LAUNCHER_TOKEN must be at least 32 characters")
    app = FastAPI(title="Unitool launcher", docs_url=None, redoc_url=None, openapi_url=None)
    launcher = DockerLauncher(policy)
    running: dict[str, RunProcess] = {}
    lock = threading.Lock()

    def check(given: str | None) -> None:
        if not given or not hmac.compare_digest(given, token):
            raise HTTPException(401, "bad launcher token")

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "running": len(running)}

    @app.post("/runs")
    async def start(request: Request, x_launcher_token: str | None = Header(default=None)) -> StreamingResponse:
        check(x_launcher_token)
        try:
            spec = RunSpec.from_json(await request.json())
            proc = launcher.start(spec)
        except (LaunchRefused, KeyError, ValueError, TypeError) as exc:
            log.warning("refused a run: %s", exc)
            raise HTTPException(400, str(exc)) from exc
        with lock:
            running[spec.run_id] = proc
        timer = threading.Timer(spec.timeout_s, proc.kill)
        timer.start()
        log.info("run container started", extra={"run": spec.run_id})

        def stream() -> Iterator[str]:
            try:
                for line in proc.lines():
                    yield json.dumps({"line": line}) + "\n"
                code = proc.wait()
                yield json.dumps({"exit": code, "stderr": proc.stderr_text()[-4000:]}) + "\n"
            finally:
                timer.cancel()
                with lock:
                    running.pop(spec.run_id, None)
                log.info("run container finished", extra={"run": spec.run_id})

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    @app.delete("/runs/{run_id}")
    def stop(run_id: str, x_launcher_token: str | None = Header(default=None)) -> dict:
        check(x_launcher_token)
        with lock:
            proc = running.get(run_id)
        if proc is None:
            raise HTTPException(404, "no such run")
        proc.kill()
        return {"ok": True}

    return app


def main() -> None:
    import socket

    import uvicorn
    configure_logging(os.environ.get("LOG_LEVEL", "INFO"), os.environ.get("LOG_FORMAT", "json"))
    socket_path = Path(os.environ.get("LAUNCHER_SOCKET", "/run/unitool/launcher.sock"))
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    socket_path.unlink(missing_ok=True)
    app = create_app(policy_from_env(), os.environ.get("LAUNCHER_TOKEN", ""))
    # Only the owner and the workers' group may connect (LAUNCHER_SOCKET_GID, the workers' group id).
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(socket_path))
    os.chmod(socket_path, 0o660)  # nosec B103 - the workers' group must connect; nobody else can
    if os.environ.get("LAUNCHER_SOCKET_GID"):
        os.chown(socket_path, -1, int(os.environ["LAUNCHER_SOCKET_GID"]))
    log.info("launcher listening", extra={"socket": str(socket_path)})
    uvicorn.run(app, fd=sock.fileno(), log_config=None, access_log=False)


if __name__ == "__main__":
    main()
