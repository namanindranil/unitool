"""Starting run containers.

A worker describes a run as a RunSpec (image, Claude arguments, environment, mounts). Before anything starts, the
spec is checked against a fixed policy: only the configured runner image, only mounts under the run's own folders,
only known environment variables. Resource limits and hardening flags are set here, never by the caller.

Two launchers:
- DockerLauncher runs `docker` itself. For local development, where the worker already has Docker.
- RemoteLauncher sends the spec to the launcher service (launcher_service.py) over a Unix socket, so workers never
  hold the Docker socket (which is root on the host). For staging and production.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

TARGETS = re.compile(r"/work|/run-config|/skills|/repos/[A-Za-z0-9_.-]{1,60}")
READ_ONLY_TARGETS = re.compile(r"/run-config|/skills|/repos/[A-Za-z0-9_.-]{1,60}")
ENV_ALLOWED = re.compile(r"ANTHROPIC_API_KEY|CLAUDE_CODE_OAUTH_TOKEN|CLAUDE_CONFIG_DIR|MAX_MCP_OUTPUT_TOKENS|"
                         r"PLATFORM_[A-Z_]{1,40}|DISABLE_[A-Z_]{1,40}|LANG|TZ")
RUN_ID = re.compile(r"[a-f0-9]{8,64}")


class LaunchRefused(RuntimeError):
    """The spec broke the policy. Nothing was started."""


@dataclass(frozen=True)
class Mount:
    host: str
    target: str
    read_only: bool = True


@dataclass(frozen=True)
class RunSpec:
    run_id: str
    image: str
    args: list[str]
    env: dict[str, str]
    mounts: list[Mount]
    timeout_s: int = 2400

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_json(d: dict[str, Any]) -> RunSpec:
        return RunSpec(run_id=str(d["run_id"]), image=str(d["image"]), args=[str(a) for a in d["args"]],
                       env={str(k): str(v) for k, v in d["env"].items()},
                       mounts=[Mount(str(m["host"]), str(m["target"]), bool(m["read_only"])) for m in d["mounts"]],
                       timeout_s=int(d.get("timeout_s", 2400)))


@dataclass(frozen=True)
class Policy:
    image: str
    allowed_roots: tuple[Path, ...]       # mount sources must resolve under one of these
    network: str = "unitool-runs"
    user: str = ""                        # uid:gid the container runs as (default: this process's)
    memory: str = "2g"
    cpus: str = "2"
    pids: int = 512
    tmp_size: str = "512m"
    extra_hosts: tuple[str, ...] = field(default=("host.docker.internal:host-gateway",))


def validate(spec: RunSpec, policy: Policy) -> None:
    if not RUN_ID.fullmatch(spec.run_id):
        raise LaunchRefused("bad run id")
    if spec.image != policy.image:
        raise LaunchRefused(f"image {spec.image!r} is not the runner image")
    if not 60 <= spec.timeout_s <= 4 * 3600:
        raise LaunchRefused("timeout out of range")
    roots = [r.resolve() for r in policy.allowed_roots]
    seen = set()
    for m in spec.mounts:
        if not TARGETS.fullmatch(m.target) or m.target in seen:
            raise LaunchRefused(f"mount target {m.target!r} is not allowed")
        seen.add(m.target)
        if READ_ONLY_TARGETS.fullmatch(m.target) and not m.read_only:
            raise LaunchRefused(f"{m.target} must be read-only")
        host = Path(m.host).resolve()
        if not any(host == r or r in host.parents for r in roots):
            raise LaunchRefused(f"mount source {m.host!r} is outside the run folders")
        if not host.exists():
            raise LaunchRefused(f"mount source {m.host!r} does not exist")
    if "/work" not in seen:
        raise LaunchRefused("a run needs its /work folder")
    for key in spec.env:
        if not ENV_ALLOWED.fullmatch(key):
            raise LaunchRefused(f"environment variable {key!r} is not allowed")


def container_name(run_id: str) -> str:
    return f"unitool-run-{run_id[:16]}"


def docker_argv(spec: RunSpec, policy: Policy) -> list[str]:
    """`docker run` with the hardening every run gets. Environment values are not on the command line (they are
    passed through this process's environment by name), so they never show up in process listings."""
    user = policy.user or f"{os.getuid()}:{os.getgid()}"
    uid, _, gid = user.partition(":")
    argv = ["docker", "run", "--rm", "-i", "--name", container_name(spec.run_id),
            "--label", f"unitool.run={spec.run_id}",
            "--user", user, "--read-only",
            "--tmpfs", f"/tmp:rw,nosuid,nodev,size={policy.tmp_size}",  # noqa: S108  # nosec B108 - the container's own tmpfs
            "--tmpfs", f"/home/runner:rw,nosuid,nodev,size=128m,uid={uid},gid={gid or uid},mode=0700",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", str(policy.pids), "--memory", policy.memory, "--memory-swap", policy.memory,
            "--cpus", policy.cpus, "--network", policy.network, "--workdir", "/work"]
    for h in policy.extra_hosts:
        argv += ["--add-host", h]
    for m in spec.mounts:
        argv += ["--mount", f"type=bind,source={Path(m.host).resolve()},target={m.target}"
                 + (",readonly" if m.read_only else "")]
    for key in sorted(spec.env):
        argv += ["-e", key]
    return [*argv, spec.image, *spec.args]


class RunProcess(Protocol):
    def lines(self) -> Iterator[str]: ...
    def wait(self) -> int: ...
    def kill(self) -> None: ...
    def stderr_text(self) -> str: ...


class Launcher(Protocol):
    def start(self, spec: RunSpec) -> RunProcess: ...


class _DockerProcess:
    def __init__(self, spec: RunSpec, policy: Policy) -> None:
        self.name = container_name(spec.run_id)
        self._err: list[str] = []
        self.proc = subprocess.Popen(docker_argv(spec, policy), env={**_docker_client_env(), **spec.env},
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, bufsize=1)
        threading.Thread(target=self._drain_err, daemon=True).start()

    def _drain_err(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            if len(self._err) < 2000:
                self._err.append(line)

    def lines(self) -> Iterator[str]:
        assert self.proc.stdout is not None
        yield from self.proc.stdout

    def wait(self) -> int:
        return self.proc.wait()

    def kill(self) -> None:
        # Killing the docker client would leave the container running: stop the container itself.
        subprocess.run(["docker", "kill", self.name], capture_output=True, timeout=30)
        self.proc.kill()

    def stderr_text(self) -> str:
        return "".join(self._err)


def _docker_client_env() -> dict[str, str]:
    keep = ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT", "TMPDIR")
    return {k: os.environ[k] for k in keep if k in os.environ}


def ensure_network(name: str) -> None:
    if subprocess.run(["docker", "network", "inspect", name], capture_output=True).returncode != 0:
        subprocess.run(["docker", "network", "create", "--driver", "bridge", name], capture_output=True, check=True)


class DockerLauncher:
    def __init__(self, policy: Policy) -> None:
        self.policy = policy
        self._network_ready = False

    def start(self, spec: RunSpec) -> RunProcess:
        validate(spec, self.policy)
        if not self._network_ready:
            ensure_network(self.policy.network)
            self._network_ready = True
        return _DockerProcess(spec, self.policy)


class _RemoteProcess:
    def __init__(self, client: Any, url: str, spec: RunSpec, token: str) -> None:
        self._client, self._token, self.run_id = client, token, spec.run_id
        self._exit: int | None = None
        self._err = ""
        self._ctx = client.stream("POST", f"{url}/runs", json=spec.to_json(), headers={"X-Launcher-Token": token},
                                  timeout=None)
        self._resp = self._ctx.__enter__()
        if self._resp.status_code != 200:
            body = self._resp.read().decode("utf-8", "replace")[:500]
            self._ctx.__exit__(None, None, None)
            raise LaunchRefused(f"launcher refused the run ({self._resp.status_code}): {body}")
        self._url = url

    def lines(self) -> Iterator[str]:
        try:
            for raw in self._resp.iter_lines():
                if not raw:
                    continue
                msg = json.loads(raw)
                if "line" in msg:
                    yield msg["line"]
                elif "exit" in msg:
                    self._exit, self._err = int(msg["exit"]), str(msg.get("stderr", ""))
        finally:
            self._ctx.__exit__(None, None, None)

    def wait(self) -> int:
        return self._exit if self._exit is not None else -1

    def kill(self) -> None:
        self._client.delete(f"{self._url}/runs/{self.run_id}", headers={"X-Launcher-Token": self._token})

    def stderr_text(self) -> str:
        return self._err


class RemoteLauncher:
    def __init__(self, socket_path: str, token: str) -> None:
        import httpx
        self._client = httpx.Client(transport=httpx.HTTPTransport(uds=socket_path))
        self._token = token

    def start(self, spec: RunSpec) -> RunProcess:
        return _RemoteProcess(self._client, "http://launcher", spec, self._token)
