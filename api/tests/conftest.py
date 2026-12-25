import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

API = Path(__file__).resolve().parents[1]
ROOT = API.parent


@pytest.fixture(scope="session")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("platform")
    home = tmp / "home"
    home.mkdir()
    (home / ".claude.json").write_text(json.dumps({"mcpServers": {
        "mysql-agent": {"type": "stdio", "command": "node", "args": ["x.js"]},
        "unitrail": {"type": "stdio", "command": "npx", "args": ["u"], "env": {"UNITRAIL_PASSWORD": "secret"}},
        "kapture": {"type": "stdio", "command": "npx", "args": ["k"],
                    "env": {"KAPTURE_BASE_URL": "https://kapture.example", "KAPTURE_USERNAME": "host-user",
                            "KAPTURE_PASSWORD": "host-secret"}}}}))
    playbooks = tmp / "playbooks"
    (playbooks / "sonic").mkdir(parents=True)
    (playbooks / "sonic" / "SKILL.md").write_text("# sonic test playbook\n")
    (playbooks / "qna").mkdir(parents=True)
    (playbooks / "qna" / "SKILL.md").write_text("# qna test playbook\n")
    (playbooks / "kapture-assistant").mkdir(parents=True)
    (playbooks / "kapture-assistant" / "SKILL.md").write_text("# kapture assistant test playbook\n")
    oncall = playbooks / "oncall"
    (oncall / "debug-oncall").mkdir(parents=True)
    (oncall / "debug-oncall" / "SKILL.md").write_text("# oncall test playbook\n")
    (oncall / "production-server-debug").mkdir(parents=True)
    (oncall / "production-server-debug" / "SKILL.md").write_text("# production-server-debug test playbook\n")
    tools = tmp / "tools"                        # a copy, so tests that export tools never touch the repository
    tools.mkdir()
    for f in (ROOT / "tools").glob("*.yaml"):
        (tools / f.name).write_text(f.read_text())
    origin = tmp / "origin"
    origin.mkdir()
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-C", str(origin)]
    subprocess.run(["git", "init", "-q", "-b", "production", str(origin)], check=True)
    (origin / "A.java").write_text("class A {}\n")
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    repos = tmp / "repos.yaml"
    repos.write_text(f"uniware:\n  url: {origin}\n  branch: production\n  path: ${{DATA_DIR}}/repos/uniware\n  refresh_minutes: 10\n")
    os.environ.update({
        "DATA_DIR": str(tmp / "data"), "SECRET_KEY": "test-secret", "ENC_KEY": Fernet.generate_key().decode(),
        "DEV_LOGIN": "1", "ADMIN_EMAILS": "boss@unicommerce.com", "CLAUDE_BIN": str(API / "tests" / "fake_claude.py"),
        "PLAYBOOKS_DIR": str(playbooks), "REPOS_FILE": str(repos), "TOOLS_DIR": str(tools),
        "FAKE_CLAUDE_LOG": str(tmp / "argv.jsonl"), "HOME": str(home), "WORKERS": "2", "WEB_DIST": str(tmp / "nodist"),
        "ENV": "test",
    })
    pg = os.environ.get("DATABASE_URL_FOR_TESTS", "")
    if pg:
        # Run the whole suite against Postgres (CI, or locally with docker compose). Start from an empty schema.
        from sqlalchemy import create_engine, text
        eng = create_engine(pg)
        with eng.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
        eng.dispose()
        os.environ["DATABASE_URL"] = pg
    else:
        os.environ.pop("DATABASE_URL", None)
    return tmp


@pytest.fixture(scope="session")
def app(env):
    sys.path.insert(0, str(API))
    from platform_api.main import app as fastapi_app
    return fastapi_app


def pytest_collection_modifyitems(config, items):
    if os.environ.get("DATABASE_URL_FOR_TESTS"):
        skip = pytest.mark.skip(reason="SQLite-specific; this run uses Postgres")
        for item in items:
            if "sqlite_only" in item.keywords:
                item.add_marker(skip)


@pytest.fixture(autouse=True)
def fresh_rate_limits(request):
    """Each test starts with empty rate-limit counters (all test clients share one address)."""
    if "app" in request.fixturenames or "client_for" in request.fixturenames:
        from platform_api.main import LIMITER
        from platform_api.ratelimit import MemoryCounter
        LIMITER.counter = MemoryCounter()
    yield


@pytest.fixture
def client_for(app):
    from fastapi.testclient import TestClient
    clients = []

    def make(email, name="", claude=True):
        """A signed-in client. With claude=True the user has connected Claude and every org-key tool has a key,
        so runs have a credential (there is no fallback)."""
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        r = c.post("/auth/dev-login", json={"email": email, "name": name})
        assert r.status_code == 200, r.text
        with_csrf(c)
        if claude:
            ensure_tool_keys()
            r = c.put("/api/me/claude", json={"token": TEST_USER_TOKEN})
            assert r.status_code == 200, r.text
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


TEST_USER_TOKEN = "sk-ant-oat01-" + "t" * 40
TEST_ORG_KEY = "sk-ant-api03-" + "k" * 40


def ensure_tool_keys():
    """Give every tool without one a (fake) org key, written straight to the database."""
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal, ToolRow, now
    from platform_api.security import Vault
    vault = Vault.from_settings(get_settings())
    with SessionLocal() as db:
        for row in db.query(ToolRow).filter(ToolRow.claude_key_enc.is_(None)):
            row.claude_key_enc, row.claude_key_last4, row.updated_at = vault.seal(TEST_ORG_KEY), "kkkk", now()
        db.commit()


def current_tools(app):
    """Published tools as the app sees them (from the database registry)."""
    from fastapi.testclient import TestClient

    from platform_api.db import SessionLocal
    with TestClient(app):
        pass
    with SessionLocal() as db:
        return app.state.registry.get(db)


def new_user(db, email, name="", **kw):
    """A user row for tests, in the Unassigned team unless team_id is given."""
    from platform_api.db import User
    from platform_api.services.teams import unassigned_team
    kw.setdefault("team_id", unassigned_team(db).id)
    u = User(email=email, name=name or email, **kw)
    db.add(u)
    db.flush()
    return u


def with_csrf(c):
    """Send the CSRF token from the us_csrf cookie on every request, as the web app does."""
    def add_token(request):
        token = c.cookies.get("us_csrf")
        if token:
            request.headers["X-CSRF-Token"] = token
    c.event_hooks["request"] = [add_token]
    return c


def wait_run(client, cid, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        data = client.get(f"/api/conversations/{cid}").json()
        if not data["busy"] and data["runs"] and data["runs"][-1]["status"] in ("done", "failed"):
            return data
        time.sleep(0.2)
    raise AssertionError("run did not finish")
