"""Run containers: launcher policy, docker hardening, container layout, and the launcher service protocol."""
import json
import threading
import time
from pathlib import Path

import pytest


def _policy(tmp_path):
    from platform_api.launcher import Policy
    for d in ("conversations/c1", "run-config/r1", "playbooks/sonic", "repos/uniware", "elsewhere"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    return Policy(image="unitool-runner:test", allowed_roots=(tmp_path / "conversations", tmp_path / "run-config",
                                                               tmp_path / "playbooks", tmp_path / "repos"),
                  user="1000:1000")


def _spec(tmp_path, **kw):
    from platform_api.launcher import Mount, RunSpec
    base = dict(run_id="ab" * 16, image="unitool-runner:test", args=["-p", "hi"],
                env={"CLAUDE_CODE_OAUTH_TOKEN": "tok", "PLATFORM_RUN_TOKEN": "rt"},
                mounts=[Mount(str(tmp_path / "conversations/c1"), "/work", read_only=False),
                        Mount(str(tmp_path / "run-config/r1"), "/run-config"),
                        Mount(str(tmp_path / "playbooks/sonic"), "/skills"),
                        Mount(str(tmp_path / "repos/uniware"), "/repos/uniware")])
    base.update(kw)
    return RunSpec(**base)


def test_valid_spec_passes(tmp_path):
    from platform_api.launcher import validate
    validate(_spec(tmp_path), _policy(tmp_path))


@pytest.mark.parametrize("change, reason", [
    ({"image": "alpine:latest"}, "not the runner image"),
    ({"run_id": "../../etc"}, "bad run id"),
    ({"env": {"AWS_SECRET_ACCESS_KEY": "x"}}, "not allowed"),
    ({"timeout_s": 10}, "timeout"),
])
def test_policy_refusals(tmp_path, change, reason):
    from platform_api.launcher import LaunchRefused, validate
    with pytest.raises(LaunchRefused, match=reason):
        validate(_spec(tmp_path, **change), _policy(tmp_path))


def test_mount_rules(tmp_path):
    from platform_api.launcher import LaunchRefused, Mount, validate
    pol = _policy(tmp_path)
    work = Mount(str(tmp_path / "conversations/c1"), "/work", read_only=False)
    cases = [
        ([work, Mount(str(tmp_path / "elsewhere"), "/skills")], "outside the run folders"),
        ([work, Mount(str(tmp_path / "conversations/c1/../../elsewhere"), "/skills")], "outside the run folders"),
        ([work, Mount("/var/run/docker.sock", "/skills")], "outside the run folders"),
        ([work, Mount(str(tmp_path / "run-config/r1"), "/run-config", read_only=False)], "must be read-only"),
        ([work, Mount(str(tmp_path / "repos/uniware"), "/etc")], "not allowed"),
        ([Mount(str(tmp_path / "run-config/r1"), "/run-config")], "needs its /work"),
    ]
    for mounts, reason in cases:
        with pytest.raises(LaunchRefused, match=reason):
            validate(_spec(tmp_path, mounts=mounts), pol)


def test_docker_argv_is_hardened_and_keeps_secrets_off_the_command_line(tmp_path):
    from platform_api.launcher import docker_argv
    argv = docker_argv(_spec(tmp_path), _policy(tmp_path))
    joined = " ".join(argv)
    for flag in ("--read-only", "--cap-drop ALL", "--security-opt no-new-privileges", "--pids-limit 512",
                 "--memory 2g", "--network unitool-runs", "--user 1000:1000", "--rm"):
        assert flag in joined, flag
    assert "tok" not in argv and "-e" in argv and "CLAUDE_CODE_OAUTH_TOKEN" in argv   # passed by name only
    assert "target=/run-config,readonly" in joined and "target=/work" in joined and "target=/work,readonly" not in joined
    assert argv[argv.index("unitool-runner:test") + 1:] == ["-p", "hi"]


def test_container_layout_command_and_mcp_config(app, env, monkeypatch):
    from platform_api import runner
    from platform_api.config import get_settings
    from platform_api.tools import load_tools
    s = get_settings()
    qna_like = load_tools(s)["sonic"]
    lay = runner.container_layout(s, qna_like)
    argv = runner.command(qna_like, s, "p", "/run-config/system.md", "/run-config/mcp.json", list(lay.repos.values()),
                          None, strict_mcp=True, layout=lay)
    allowed = argv[argv.index("--allowedTools") + 1]
    assert "mcp__atlassian__getJiraIssue" in allowed and "mcp__claude_ai_Atlassian_MCP__" not in allowed
    assert "Bash(curl:*)" not in allowed and "/usr/local/bin/python -I /opt/unitool/convert.py" in allowed
    assert argv[argv.index("--add-dir") + 1] == "/skills" and "/repos/uniware" in argv
    assert "/opt/unitool/guard.py" in argv[argv.index("--settings") + 1]
    monkeypatch.setenv("KAPTURE_BASE_URL", "https://kapture.example")
    from dataclasses import replace
    tool = replace(qna_like, mcp_servers=("kapture",))
    cfg = runner.mcp_config(tool, s, ("me@unicommerce.com", "pw"), lay, ("me@unicommerce.com", "jira-tok", ""))
    servers = cfg["mcpServers"]
    assert servers["kapture"]["command"] == "kapture-crm-mcp"
    assert servers["kapture"]["env"] == {"KAPTURE_BASE_URL": "https://kapture.example",
                                         "KAPTURE_USERNAME": "me@unicommerce.com", "KAPTURE_PASSWORD": "pw"}
    assert servers["atlassian"]["args"] == ["-I", "/opt/unitool/atlassian_mcp.py"]
    assert servers["atlassian"]["env"]["ATLASSIAN_TOKEN"] == "jira-tok"
    assert servers["platform"]["command"] == "/usr/local/bin/python"
    e = runner.env(s, tool, {"CLAUDE_CODE_OAUTH_TOKEN": "tok"}, "/work/.claude", lay)
    assert "HOME" not in e and "PATH" not in e and e["PLATFORM_CONVERT"] == "/opt/unitool/convert.py"


def test_tools_with_unpackaged_connectors_do_not_run_in_containers(app, env, monkeypatch, tmp_path):
    from dataclasses import replace

    from platform_api import runner
    from platform_api.config import get_settings
    from platform_api.tools import load_tools
    s = replace(get_settings(), run_isolation="container")
    tools = load_tools(s)
    assert runner.isolation(s, tmp_path / "a", None, tools["sonic"]).container is False      # needs mysql-agent
    assert runner.isolation(s, tmp_path / "b", None, replace(tools["sonic"], mcp_servers=())).container is True


def test_run_turn_in_a_container_through_the_launcher(app, env, monkeypatch, tmp_path):
    """The whole turn path with container isolation; the 'container' is the fake claude run locally."""
    from dataclasses import replace

    from platform_api import runner
    from platform_api.config import get_settings
    from platform_api.tools import load_tools
    s = replace(get_settings(), run_isolation="container")
    tool = replace(load_tools(s)["sonic"], mcp_servers=(), repos=())
    started = {}

    class FakeLauncher:
        def start(self, spec):
            started["spec"] = spec
            mounts = {m.target: m.host for m in spec.mounts}
            started["cfg"] = Path(mounts["/run-config"])
            mcp = json.loads((started["cfg"] / "mcp.json").read_text())
            started["servers"] = sorted(mcp["mcpServers"])
            # run the fake claude with the host paths standing in for the container's
            args = [a.replace("/run-config", str(started["cfg"])) for a in spec.args]
            errlog = open(tmp_path / "err.log", "w+")  # noqa: SIM115 - handed to the process; test temp file
            return runner._HostProcess([s.claude_bin, *args], Path(mounts["/work"]),
                                       {"PATH": "/usr/bin:/bin", **spec.env}, errlog)

    monkeypatch.setattr(runner, "launcher_for", lambda _s: FakeLauncher())
    workdir = env / "data" / "conversations" / "container-turn"
    workdir.mkdir(parents=True, exist_ok=True)
    events = []
    res, _, files = runner.run_turn(s=s, skill=tool, repos={}, workdir=workdir, prompt="Run on CR-1",
                                    user_name="U", user_email="u@unicommerce.com", resume=None,
                                    emit=lambda k, p: events.append(k), run_token="rt",
                                    credential={"CLAUDE_CODE_OAUTH_TOKEN": "tok"},
                                    jira_login=("u@unicommerce.com", "jira-tok", ""), run_id="cd" * 16)
    assert not res.is_error and res.final_text
    spec = started["spec"]
    assert spec.image == s.runner_image and spec.env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok"
    assert spec.env["CLAUDE_CONFIG_DIR"] == "/work/.claude"
    assert started["servers"] == ["atlassian", "platform"]
    assert not started["cfg"].exists()                       # credentials file removed when the run ended
    assert any(f["name"] == "CR-1-sonic-v1.md" for f in files)


def test_launcher_service_and_client_over_a_unix_socket(tmp_path, monkeypatch):
    import uvicorn

    from platform_api import launcher as L
    from platform_api.launcher_service import create_app
    policy = _policy(tmp_path)
    token = "t" * 40
    killed = []

    class FakeProc:
        def __init__(self):
            self._lines = ['{"type": "system", "subtype": "init", "session_id": "s"}\n', '{"type": "result"}\n']

        def lines(self):
            for x in self._lines:
                time.sleep(0.05)
                yield x

        def wait(self):
            return 0

        def kill(self):
            killed.append(True)

        def stderr_text(self):
            return "warn"

    monkeypatch.setattr(L.DockerLauncher, "start", lambda self, spec: (L.validate(spec, self.policy), FakeProc())[1])
    sock = str(Path("/tmp") / f"unitool-test-{time.time_ns()}.sock")
    server = uvicorn.Server(uvicorn.Config(create_app(policy, token), uds=sock, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if Path(sock).exists():
            break
        time.sleep(0.05)
    try:
        client = L.RemoteLauncher(sock, token)
        proc = client.start(_spec(tmp_path))
        lines = list(proc.lines())
        assert len(lines) == 2 and json.loads(lines[0])["session_id"] == "s"
        assert proc.wait() == 0 and proc.stderr_text() == "warn"
        with pytest.raises(L.LaunchRefused, match="401"):
            L.RemoteLauncher(sock, "wrong" * 10).start(_spec(tmp_path))
        with pytest.raises(L.LaunchRefused, match="not the runner image"):
            client.start(_spec(tmp_path, image="alpine:latest"))
    finally:
        server.should_exit = True
        t.join(timeout=5)
        Path(sock).unlink(missing_ok=True)


@pytest.mark.skipif(not __import__("os").environ.get("RUN_DOCKER_TESTS"), reason="set RUN_DOCKER_TESTS=1 (needs Docker)")
def test_turn_runs_in_a_real_hardened_container(app, env, monkeypatch):
    """End to end with Docker: build the test runner image first (see tests/docker/runner-test.Dockerfile)."""
    import getpass
    import os
    from dataclasses import replace

    from platform_api import runner
    from platform_api.config import get_settings
    from platform_api.tools import load_tools
    # The test suite points HOME at a temp folder; keep the Docker client's own config (context, credentials).
    monkeypatch.setenv("DOCKER_CONFIG", os.path.join(os.path.expanduser("~" + getpass.getuser()), ".docker"))
    monkeypatch.setattr(runner, "_LAUNCHER", None)
    s = replace(get_settings(), run_isolation="container", runner_image="unitool-runner:test",
                runner_network="unitool-runs-test")
    tool = replace(load_tools(s)["sonic"], mcp_servers=(), repos=())
    workdir = env / "data" / "conversations" / "docker-turn"
    workdir.mkdir(parents=True, exist_ok=True)
    res, _, files = runner.run_turn(s=s, skill=tool, repos={}, workdir=workdir, prompt="Run on CR-1",
                                    user_name="U", user_email="u@unicommerce.com", resume=None,
                                    emit=lambda k, p: None, run_token="rt", run_id="ef" * 16,
                                    credential={"CLAUDE_CODE_OAUTH_TOKEN": "tok"})
    assert not res.is_error, res.error
    assert res.session_id == "sess-1" and any(f["name"] == "CR-1-sonic-v1.md" for f in files)
    assert (workdir / "out" / "CR-1-sonic-v1.md").exists()
    assert not list((s.data_dir / "run-config").iterdir())        # credentials folder removed
