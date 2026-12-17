import json
from pathlib import Path

from tests.conftest import wait_run


def last_call(env):
    return [json.loads(line) for line in Path(env / "argv.jsonl").read_text().splitlines()][-1]


def test_server_config_uses_user_login_never_host(env, app):
    from platform_api import kapture
    cfg = kapture.server_config_for("me@unicommerce.com", "my-pass")
    assert cfg["env"]["KAPTURE_USERNAME"] == "me@unicommerce.com" and cfg["env"]["KAPTURE_PASSWORD"] == "my-pass"
    assert "host-secret" not in json.dumps(cfg) and cfg["env"]["KAPTURE_BASE_URL"] == "https://kapture.example"


def test_connect_kapture_stores_encrypted(client_for, monkeypatch):
    from platform_api import kapture as kapture_mod
    from platform_api.db import KaptureCredential, SessionLocal
    monkeypatch.setattr(kapture_mod, "verify", lambda u, p: {"name": "Test Person"} if p == "good-pass" else (_ for _ in ()).throw(ValueError("Kapture rejected that login: The Username or Password you entered is incorrect.")))
    c = client_for("kap@unicommerce.com", "Kap")
    bad = c.put("/api/me/kapture", json={"username": "kap@unicommerce.com", "password": "nope"})
    assert bad.status_code == 400 and "incorrect" in bad.json()["detail"]
    ok = c.put("/api/me/kapture", json={"username": "kap@unicommerce.com", "password": "good-pass"})
    assert ok.status_code == 200 and ok.json()["displayName"] == "Test Person"
    me = c.get("/api/me").json()
    assert me["kapture"] == {"connected": True, "username": "kap@unicommerce.com", "displayName": "Test Person"}
    db = SessionLocal()
    row = db.get(KaptureCredential, me["id"])
    assert row.password_enc != "good-pass" and "good-pass" not in row.password_enc
    from platform_api.config import get_settings
    from platform_api.security import Vault
    assert Vault.from_settings(get_settings()).open(row.password_enc) == "good-pass"
    db.close()
    assert c.delete("/api/me/kapture").json()["connected"] is False
    assert c.get("/api/me").json()["kapture"]["connected"] is False


def test_oncall_run_without_kapture_gets_notice_and_no_server(client_for, env):
    admin = client_for("boss@unicommerce.com")
    admin.delete("/api/me/kapture")
    cid = admin.post("/api/conversations", json={"skillId": "oncall", "text": "Debug UC1"}).json()["id"]
    data = wait_run(admin, cid)
    call = last_call(env)
    assert "kapture" not in call["servers"] and "mysql-agent" in call["servers"]
    assert any(e["kind"] == "notice" and "Kapture is not connected" in e["text"] for e in data["runs"][-1]["events"])
    ctx = (env / "data" / "conversations" / cid / "input" / "context.md").read_text()
    assert "Kapture: NOT CONNECTED" in ctx


def test_oncall_run_with_kapture_uses_the_users_login(client_for, env, monkeypatch):
    from platform_api import kapture as kapture_mod
    monkeypatch.setattr(kapture_mod, "verify", lambda u, p: {"name": "Boss"})
    admin = client_for("boss@unicommerce.com")
    assert admin.put("/api/me/kapture", json={"username": "boss@unicommerce.com", "password": "boss-pass"}).status_code == 200
    cid = admin.post("/api/conversations", json={"skillId": "oncall", "text": "Debug UC2"}).json()["id"]
    wait_run(admin, cid)
    call = last_call(env)
    assert "kapture" in call["servers"] and call["kapture_user"] == "boss@unicommerce.com" and call["kapture_pw"] == "boss-pass"
    # the per-run MCP config (which holds the password) is deleted after the run
    assert not any((env / "data" / "private").glob("mcp-*.json"))
