"""Claude access: each tool runs on its own org key or on each user's own Claude login, with no fallback."""
import json
import uuid

from tests.conftest import TEST_USER_TOKEN, wait_run


def _uid(client):
    return client.get("/api/me").json()["id"]


def _last_run_env(env):
    return json.loads((env / "argv.jsonl").read_text().strip().splitlines()[-1])


def _into_tech(boss, client, role="member"):
    tech = next(t for t in boss.get("/api/admin/teams").json() if t["name"] == "Tech")
    assert boss.patch(f"/api/admin/users/{_uid(client)}", json={"teamId": tech["id"], "role": role}).status_code == 200


def test_user_login_tools_need_the_users_own_claude(client_for, env):
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"eng-{uuid.uuid4().hex[:6]}@unicommerce.com", claude=False)
    _into_tech(boss, c)
    oncall = next(t for t in c.get("/api/skills").json() if t["id"] == "oncall")
    assert oncall["claudeMode"] == "user_login" and "Connect Claude" in oncall["claudeBlocked"]
    r = c.post("/api/conversations", json={"skillId": "oncall", "text": "why is CR-1 slow"})
    assert r.status_code == 409 and "Connect Claude" in r.json()["detail"]
    assert c.put("/api/me/claude", json={"token": "sk-ant-api03-" + "x" * 40}).status_code == 400   # an API key
    assert c.put("/api/me/claude", json={"token": "not a token at all, clearly"}).status_code == 400
    token = "sk-ant-oat01-" + "u" * 36 + "ab12"
    me = c.put("/api/me/claude", json={"token": token}).json()
    assert me == {**me, "connected": True, "last4": "ab12", "error": ""}
    assert c.get("/api/me").json()["claude"]["connected"] is True
    assert token not in json.dumps(c.get("/api/me").json())                     # never shown back
    cid = c.post("/api/conversations", json={"skillId": "oncall", "text": "why is CR-1 slow"}).json()["id"]
    assert wait_run(c, cid)["runs"][-1]["status"] == "done"
    ran = _last_run_env(env)
    assert ran["token_last4"] == "ab12" and not ran["key_last4"]                # the user's login, nothing else
    assert c.delete("/api/me/claude").json()["connected"] is False
    assert c.post(f"/api/conversations/{cid}/messages", json={"text": "again"}).status_code == 409


def test_org_key_tools_run_on_the_tools_key(client_for, env, monkeypatch):
    from platform_api.services import claude_access
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"any-{uuid.uuid4().hex[:6]}@unicommerce.com")
    checked = []
    monkeypatch.setattr(claude_access, "verify_org_key", lambda key: checked.append(key))
    key = "sk-ant-api03-" + "q" * 36 + "QN42"
    out = boss.put("/api/tools/qna/claude-key", json={"key": key}).json()
    assert out["hasKey"] and out["last4"] == "QN42" and checked == [key]
    try:
        r = c.post("/api/conversations", json={"skillId": "qna", "text": "what is a SOI"})
        assert r.status_code == 200, r.text
        cid = r.json()["id"]
        assert wait_run(c, cid)["runs"][-1]["status"] == "done"
        ran = _last_run_env(env)
        assert ran["key_last4"] == "QN42" and not ran["token_last4"]           # the tool's key, not the user's login
        history = boss.get("/api/admin/tools/history").json()
        assert any(h["toolId"] == "qna" and h["field"] == "claude_key" and h["to"] == "…QN42" for h in history)
        assert key not in json.dumps(history)
        assert boss.delete("/api/tools/qna/claude-key").json()["hasKey"] is False
        qna = next(t for t in c.get("/api/skills").json() if t["id"] == "qna")
        assert "no Claude key" in qna["claudeBlocked"]
        assert c.post("/api/conversations", json={"skillId": "qna", "text": "hi"}).status_code == 409
    finally:
        boss.put("/api/tools/qna/claude-key", json={"key": key})


def test_only_the_owning_teams_admins_set_a_tools_key(client_for, monkeypatch):
    from platform_api.services import claude_access
    monkeypatch.setattr(claude_access, "verify_org_key", lambda key: None)
    boss = client_for("boss@unicommerce.com")
    tag = uuid.uuid4().hex[:6]
    tech_lead, tech_member = client_for(f"tl-{tag}@unicommerce.com"), client_for(f"tm-{tag}@unicommerce.com")
    _into_tech(boss, tech_lead, "team_admin")
    _into_tech(boss, tech_member)
    key = "sk-ant-api03-" + "z" * 40
    assert tech_lead.put("/api/tools/oncall/claude-key", json={"key": key}).status_code == 200     # Tech owns it
    assert tech_lead.put("/api/tools/sonic/claude-key", json={"key": key}).status_code == 403      # Product owns it
    assert tech_member.put("/api/tools/oncall/claude-key", json={"key": key}).status_code == 403
    assert tech_lead.put("/api/tools/nope/claude-key", json={"key": key}).status_code == 404
    assert tech_lead.put("/api/tools/oncall/claude-key", json={"key": "sk-ant-oat01-" + "z" * 40}).status_code == 400
    monkeypatch.setattr(claude_access, "verify_org_key",
                        lambda key: (_ for _ in ()).throw(ValueError("Anthropic rejected this key.")))
    r = tech_lead.put("/api/tools/oncall/claude-key", json={"key": key})
    assert r.status_code == 400 and "rejected" in r.json()["detail"]


def test_a_rejected_login_is_reported_and_recorded(client_for, monkeypatch):
    from platform_api.services import claude_access
    assert claude_access.looks_like_auth_failure("API Error: 401 {\"type\":\"authentication_error\"}")
    assert claude_access.looks_like_auth_failure("Invalid API key · Please run /login")
    assert not claude_access.looks_like_auth_failure("the run timed out")


def test_test_token_constant_is_a_login_token():
    assert TEST_USER_TOKEN.startswith("sk-ant-oat")


def test_jira_reads_go_through_unitools_server_with_the_persons_jira_token(client_for, env):
    """Runs use an explicit Claude token, which never carries this machine's claude.ai connectors, so Jira and
    Confluence are read through Unitool's own read-only server with the person's Jira token, isolated or not."""
    from platform_api.config import get_settings
    from platform_api.db import JiraCredential, SessionLocal, now
    from platform_api.security import Vault
    from tests.conftest import wait_run
    assert get_settings().run_isolation == "none"
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"jira-{uuid.uuid4().hex[:6]}@unicommerce.com")
    _into_tech(boss, c)
    vault = Vault.from_settings(get_settings())
    with SessionLocal() as db:
        db.add(JiraCredential(user_id=_uid(c), email="me@unicommerce.com", token_enc=vault.seal("jira-token-xyz"),
                              account_id="acc", display_name="Me", verified_at=now(), api_base=""))
        db.commit()
    cid = c.post("/api/conversations", json={"skillId": "sonic", "text": "Run on CR-5968"}).json()["id"]
    assert wait_run(c, cid)["runs"][-1]["status"] == "done"
    ran = _last_run_env(env)
    allowed = ran["argv"][ran["argv"].index("--allowedTools") + 1]
    assert "atlassian" in ran["servers"]
    assert "mcp__atlassian__getJiraIssue" in allowed and "mcp__claude_ai_Atlassian_MCP__" not in allowed
