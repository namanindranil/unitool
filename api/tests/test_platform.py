import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import wait_run

API = Path(__file__).resolve().parents[1]


def test_domain_is_enforced(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        assert c.post("/auth/dev-login", json={"email": "someone@gmail.com"}).status_code == 403
        assert c.get("/api/me").status_code == 401


def test_teams_and_tool_visibility(client_for):
    admin = client_for("boss@unicommerce.com", "Boss")
    me = admin.get("/api/me").json()
    assert me["isAdmin"] and me["role"] == "super_admin" and me["locked"]
    assert set(me["skills"]) == {"sonic", "oncall", "qna"}

    member = client_for("ritika@unicommerce.com", "Ritika")
    mine = member.get("/api/me").json()
    assert mine["team"]["name"] == "Unassigned" and mine["role"] == "member"
    assert mine["skills"] == ["qna"]                                     # Info Lookup is open to everyone
    assert member.post("/api/conversations", json={"skillId": "sonic", "text": "hi"}).status_code == 403
    assert member.get("/api/admin/users").status_code == 403

    tid = admin.post("/api/admin/teams", json={"name": "Support L2", "tools": ["sonic"]}).json()["id"]
    uid = mine["id"]
    assert admin.patch(f"/api/admin/users/{uid}", json={"teamId": tid}).status_code == 200
    skills = {s["id"]: s for s in member.get("/api/skills").json()}
    assert skills["sonic"]["granted"] and not skills["oncall"]["granted"]
    assert member.post("/api/conversations", json={"skillId": "oncall", "text": "UC1"}).status_code == 403

    # Access request -> super admin grants to the person only.
    assert member.post("/api/skills/oncall/request").json()["ok"]
    req = [r for r in admin.get("/api/admin/requests").json() if r["user"]["id"] == uid]
    assert req and req[0]["skillId"] == "oncall" and req[0]["user"]["team"] == "Support L2"
    admin.post(f"/api/admin/requests/{req[0]['id']}", json={"decision": "grant_user"})
    assert set(member.get("/api/me").json()["skills"]) == {"sonic", "oncall", "qna"}


def test_cannot_demote_or_disable_self(client_for):
    admin = client_for("boss@unicommerce.com")
    me = admin.get("/api/me").json()
    assert admin.patch(f"/api/admin/users/{me['id']}", json={"role": "member"}).status_code == 400
    assert admin.patch(f"/api/admin/users/{me['id']}", json={"disabled": True}).status_code == 400


def test_chat_turn_proposal_approval_and_usage(client_for, env, monkeypatch):
    admin = client_for("boss@unicommerce.com", "Boss")
    r = admin.post("/api/conversations", json={"skillId": "sonic", "text": "Run on CR-1"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    data = wait_run(admin, cid)
    run = data["runs"][-1]
    assert run["status"] == "done" and run["costUsd"] == pytest.approx(0.42) and run["guardBlocks"] == 1
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    kinds = [e["kind"] for e in run["events"]]
    assert "step" in kinds and "blocked" in kinds and "file" in kinds
    assert any(e.get("text") == "Read CR-1" for e in run["events"])
    files = admin.get(f"/api/conversations/{cid}/files").json()
    assert files[0]["name"] == "CR-1-sonic-v1.md"
    assert admin.get(f"/api/conversations/{cid}/files/CR-1-sonic-v1.md").text == "# CR-1 doc\n"
    assert admin.get(f"/api/conversations/{cid}/files/..%2Fsecret").status_code in (400, 404)

    # The command the platform built: guarded, no direct Jira writes, skill files readable, code clone added.
    calls = [json.loads(line) for line in Path(env / "argv.jsonl").read_text().splitlines()]
    argv = calls[-1]["argv"]
    allowed = argv[argv.index("--allowedTools") + 1].split(",")
    disallowed = argv[argv.index("--disallowedTools") + 1].split(",")
    assert "mcp__platform__propose_jira_comment" in allowed
    assert "mcp__claude_ai_Atlassian_MCP__addOrEditJiraIssueComment" in disallowed
    assert "AskUserQuestion" in disallowed and "--resume" not in argv
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert not calls[-1]["env_has_key"]                     # pilot: the logged-in subscription, no API key
    assert str(env / "data" / "repos" / "uniware") in argv

    # Follow-up resumes the same Claude session.
    admin.post(f"/api/conversations/{cid}/messages", json={"text": "and Q2?"})
    wait_run(admin, cid)
    argv2 = [json.loads(line) for line in Path(env / "argv.jsonl").read_text().splitlines()][-1]["argv"]
    assert argv2[argv2.index("--resume") + 1] == "sess-1"

    # Approval: needs a connected Jira, then posts the converted body as the user.
    proposals = admin.get(f"/api/conversations/{cid}").json()["proposals"]
    pid = proposals[0]["id"]
    assert proposals[0]["status"] == "pending" and proposals[0]["target"] == "CR-1"
    assert admin.post(f"/api/proposals/{pid}/approve", json={}).status_code == 412

    from platform_api import jira as jira_mod
    posted = {}
    monkeypatch.setattr(jira_mod, "verify", lambda site, e, t, cloud="": {"accountId": "acc", "displayName": "Boss B", "base": site})
    monkeypatch.setattr(jira_mod, "post_comment",
                        lambda site, e, t, key, body, base="": posted.update(key=key, body=body, token=t, base=base) or {"commentId": "9"})
    assert admin.put("/api/me/jira", json={"email": "boss@unicommerce.com", "token": "tok-1234567890"}).status_code == 200
    r = admin.post(f"/api/proposals/{pid}/approve", json={})
    assert r.status_code == 200 and r.json()["status"] == "posted"
    assert posted["key"] == "CR-1" and posted["token"] == "tok-1234567890"
    assert "||Q||Owner||" in posted["body"] and "*\\[CR solutioning\\] Needs info | Config*" in posted["body"]
    assert admin.post(f"/api/proposals/{pid}/approve", json={}).status_code == 409

    usage = admin.get("/api/admin/usage?days=7").json()
    boss = next(u for u in usage["byUser"] if u["user"]["email"] == "boss@unicommerce.com")
    assert boss["runs"] >= 2 and boss["costUsd"] >= 0.84 and "sonic" in {s["skillId"] for s in boss["skills"]}
    assert boss["writes"]["posted"] >= 1
    actions = {a["action"] for a in admin.get("/api/admin/audit").json()}
    assert {"run_started", "run_finished", "proposal_drafted", "proposal_posted", "guard_blocked"} <= actions


def test_other_users_cannot_see_conversation(client_for):
    admin = client_for("boss@unicommerce.com")
    cid = admin.post("/api/conversations", json={"skillId": "sonic", "text": "Run on CR-2"}).json()["id"]
    wait_run(admin, cid)
    other = client_for("someone@unicommerce.com")
    assert other.get(f"/api/conversations/{cid}").status_code == 404
    assert other.get(f"/api/conversations/{cid}/files/CR-1-sonic-v1.md").status_code == 404


def test_failed_run_is_recorded(client_for):
    admin = client_for("boss@unicommerce.com")
    cid = admin.post("/api/conversations", json={"skillId": "sonic", "text": "please FAIL"}).json()["id"]
    data = wait_run(admin, cid)
    assert data["runs"][-1]["status"] == "failed" and "boom" in data["runs"][-1]["error"]


def test_event_stream(client_for):
    admin = client_for("boss@unicommerce.com")
    cid = admin.post("/api/conversations", json={"skillId": "sonic", "text": "Run on CR-3"}).json()["id"]
    wait_run(admin, cid)
    text = admin.get(f"/api/conversations/{cid}/events?after=0").text
    assert "event: step" in text and "event: status" in text and "event: idle" in text


# ---------- guard ----------

def guard(mode, ti, attachments="1"):
    env = {"PLATFORM_PY": "/v/py", "PLATFORM_CONVERT": "/b/convert.py", "PLATFORM_ATTACHMENTS": attachments,
           "PATH": "/usr/bin:/bin"}
    r = subprocess.run([sys.executable, "-I", str(API / "platform_api" / "guard.py"), mode],
                       input=json.dumps({"tool_input": ti}), capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if r.stdout.strip() else None


URL = "https://api.media.atlassian.com/file/9e61b91d-62/binary?token=eyJ.a-b_c&client=c06&dl=true&name=a+b.docx"


@pytest.mark.parametrize("cmd,ok", [
    (f"curl --location '{URL}' --output './input/attachments/1-a b.docx'", True),
    ("/v/py -I /b/convert.py './input/attachments/1-a.xlsx'", True),
    (f"curl --location '{URL}' --output '/etc/passwd'", False),
    (f"curl --location '{URL}' --output './input/attachments/a.docx'; cat ~/.ssh/id_rsa", False),
    ("curl --location 'https://evil.com/file/x/binary?t=1' --output './input/attachments/a'", False),
    ("ls", False),
])
def test_guard_bash(cmd, ok):
    assert (guard("bash", {"command": cmd}) is None) == ok


def test_guard_bash_off_without_attachments():
    assert "not available" in guard("bash", {"command": f"curl --location '{URL}' --output './input/attachments/a'"}, "0")


@pytest.mark.parametrize("sql,ok", [
    ("SELECT id FROM gatepass WHERE tenant_id = 5 LIMIT 50", True),
    ("with t as (select 1) select * from t", True),
    ("EXPLAIN SELECT 1", True),
    ("SELECT 'update me' AS note LIMIT 1", True),
    ("UPDATE gatepass SET status='CLOSED'", False),
    ("SELECT 1; DELETE FROM t", False),
    ("DELETE FROM t", False),
    ("SELECT * INTO OUTFILE '/tmp/x' FROM t", False),
    ("select 1 /* ; drop table t */", True),
    ("SET GLOBAL read_only=0", False),
])
def test_guard_mysql_query(sql, ok):
    assert (guard("mysql_query", {"sql": sql}) is None) == ok


@pytest.mark.parametrize("ti,ok", [
    ({"name": "c1", "serverName": "Cloud19"}, True),
    ({"name": "c1", "serverName": "Cloud19", "options": {"readOnly": False}}, False),
    ({"name": "c1", "mysql": {"host": "primary.db", "user": "root"}}, False),
    ({"name": "c1", "serverName": "X", "catalogPath": "/tmp/evil.json"}, False),
    ({"name": "c1"}, False),
])
def test_guard_mysql_connect(ti, ok):
    assert (guard("mysql_connect", ti) is None) == ok


# ---------- markdown -> Jira wiki ----------

def test_md_to_wiki():
    from platform_api.jira import md_to_wiki
    md = ("## Overview\n**Won't do** · Data change with `code`.\n\n| Tag | Finding |\n|---|---|\n| Fact | A |\n\n"
          "- one\n  - nested\n1. first\n\n---\n```sql\nSELECT 1;\n```\n[link](https://x.y/z)")
    wiki = md_to_wiki(md)
    assert "h2. Overview" in wiki and "*Won't do*" in wiki and "{{code}}" in wiki
    assert "||Tag||Finding||" in wiki and "|Fact|A|" in wiki
    assert "* one" in wiki and "** nested" in wiki and "# first" in wiki and "----" in wiki
    assert "{code:sql}\nSELECT 1;\n{code}" in wiki and "[link|https://x.y/z]" in wiki


def test_steps_describe():
    from platform_api.steps import describe
    assert describe("mcp__claude_ai_Atlassian_MCP__getJiraIssue", {"issueIdOrKey": "CR-9"}, {}) == ("jira", "Read CR-9")
    assert describe("Read", {"file_path": "/r/u/UniwareCore/A.java"}, {"uniware": "/r/u"}) == ("code", "Read A.java")
    assert describe("mcp__mysql-agent__execute_query", {"sql": "SELECT 1"}, {})[0] == "data"
    assert describe("mcp__claude_ai_Atlassian_MCP__atlassianUserInfo", {}, {}) is None


def test_turn_usage_subtracts_previous_session_totals():
    from types import SimpleNamespace

    from platform_api.worker import turn_usage
    def mu(i, o, r, w):
        return {"claude-sonnet-5-5": {"inputTokens": i, "outputTokens": o, "cacheReadInputTokens": r, "cacheCreationInputTokens": w}}
    r1 = SimpleNamespace(session_id="s", cost_usd=0.62, model_usage=mu(10, 4297, 129479, 63175), usage={})
    d1, t1 = turn_usage({}, r1)
    assert d1["cost"] == 0.62 and d1["output"] == 4297
    r2 = SimpleNamespace(session_id="s", cost_usd=1.19, model_usage=mu(32, 9392, 908623, 102403), usage={})
    d2, t2 = turn_usage(t1, r2)
    assert abs(d2["cost"] - 0.57) < 1e-9 and d2["output"] == 5095 and d2["cacheWrite"] == 39228
    r3 = SimpleNamespace(session_id="new", cost_usd=0.3, model_usage=mu(1, 100, 0, 5000), usage={})
    d3, _ = turn_usage(t2, r3)                      # session changed: nothing to subtract
    assert d3["cost"] == 0.3 and d3["output"] == 100


def test_command_uses_skill_model_effort_and_blocks_subagents(app, env):
    from platform_api import runner
    from platform_api.config import get_settings
    sk = app.state.skills["sonic"]
    cmd = runner.command(sk, get_settings(), "hi", Path("/s.md"), Path("/m.json"), [], None)
    assert cmd[cmd.index("--model") + 1] == "claude-sonnet-5-5" and cmd[cmd.index("--effort") + 1] == "medium"
    disallowed = cmd[cmd.index("--disallowedTools") + 1].split(",")
    assert "Agent" in disallowed and "Task" in disallowed


def test_verify_falls_back_to_scoped_token_url(monkeypatch):
    from platform_api import jira
    calls = []

    class R:
        def __init__(self, code): self.status_code = code
        def raise_for_status(self): pass
        def json(self): return {"accountId": "a1", "displayName": "Naman"}

    def fake_get(url, **kw):
        calls.append(url)
        return R(401) if url.startswith("https://site") else R(200)
    monkeypatch.setattr(jira.requests, "get", fake_get)
    me = jira.verify("https://site", "e@x.com", "tok", "cloud-1")
    assert me["base"] == "https://api.atlassian.com/ex/jira/cloud-1" and len(calls) == 2
    monkeypatch.setattr(jira.requests, "get", lambda url, **kw: R(401))
    import pytest as _p
    with _p.raises(ValueError, match="rejected"):
        jira.verify("https://site", "e@x.com", "bad", "cloud-1")


def test_tool_is_mcps_plus_one_or_more_skills(app, env, tmp_path):
    from platform_api import runner
    from platform_api.config import get_settings
    from platform_api.tools import load_tools
    tools = app.state.skills
    oncall = tools["oncall"]
    assert [s.name for s in oncall.skills] == ["debug-oncall", "production-server-debug"] and oncall.available
    assert oncall.files_dir.name == "oncall" and "Kapture" in oncall.public()["connections"]
    assert oncall.public()["skills"] == ["debug-oncall", "production-server-debug"]
    prompt = runner.build_system_prompt(oncall, "U", "u@unicommerce.com")
    assert prompt.index("# Skill: debug-oncall") < prompt.index("# Skill: production-server-debug")
    assert "this tool has 2 skill(s)" in prompt
    # older single-entry manifests still load
    d = tmp_path / "tools"
    d.mkdir()
    (d / "legacy.yaml").write_text("id: legacy\nname: Legacy\ndescription: x\nentry: ${PLAYBOOKS_DIR}/sonic/SKILL.md\n"
                                   "skill_dir: ${PLAYBOOKS_DIR}/sonic\ntools: [mcp__x__y]\n")
    from dataclasses import replace
    legacy = load_tools(replace(get_settings(), tools_dir=d))["legacy"]
    assert legacy.available and legacy.mcp_tools == ("mcp__x__y",) and legacy.skills[0].name == "sonic"


def test_qna_is_open_to_everyone_read_only_and_cheap(app, client_for, env):
    from platform_api import runner
    from platform_api.config import get_settings
    qna = app.state.skills["qna"]
    assert qna.everyone and qna.knowledge == "read" and qna.model == "claude-haiku-5-5"
    assert qna.recommended_model == "claude-haiku-5-5" and not qna.mcp_servers and not qna.proposals
    newbie = client_for("newbie@unicommerce.com")
    assert newbie.get("/api/me").json()["skills"] == ["qna"]
    cmd = runner.command(qna, get_settings(), "q", Path("/s.md"), Path("/m.json"), [], None)
    allowed = cmd[cmd.index("--allowedTools") + 1].split(",")
    disallowed = cmd[cmd.index("--disallowedTools") + 1].split(",")
    assert "mcp__platform__kb_search" in allowed and "mcp__platform__kb_propose" not in allowed
    assert "mcp__platform__kb_propose" in disallowed and "mcp__platform__propose_jira_comment" not in allowed
    assert "mcp__claude_ai_Atlassian_MCP__searchConfluence" in allowed and cmd[cmd.index("--model") + 1] == "claude-haiku-5-5"


def test_admin_changes_tool_model_with_history(client_for, env):
    admin = client_for("boss@unicommerce.com", "Boss")
    member = client_for("member2@unicommerce.com")
    assert member.get("/api/admin/tools").status_code == 403
    data = admin.get("/api/admin/tools").json()
    ids = {m["id"] for m in data["modelOptions"]}
    assert {"claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"} == ids
    sonic = next(t for t in data["tools"] if t["id"] == "sonic")
    assert sonic["recommendedModel"] == "claude-sonnet-5-5"
    assert admin.put("/api/admin/tools/sonic/model", json={"model": "gpt-4"}).status_code == 400
    r = admin.put("/api/admin/tools/sonic/model", json={"model": "claude-opus-5-5"})
    assert r.json()["changed"] is True
    assert admin.put("/api/admin/tools/sonic/model", json={"model": "claude-opus-5-5"}).json()["changed"] is False
    hist = admin.get("/api/admin/tools/history").json()
    assert hist[0]["toolId"] == "sonic" and hist[0]["from"] == "claude-sonnet-5-5" and hist[0]["to"] == "claude-opus-5-5"
    assert hist[0]["user"]["name"] == "Boss"
    # the next run uses the admin's choice
    cid = admin.post("/api/conversations", json={"skillId": "sonic", "text": "Run on CR-9"}).json()["id"]
    wait_run(admin, cid)
    argv = [json.loads(line) for line in Path(env / "argv.jsonl").read_text().splitlines()][-1]["argv"]
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5"
    skills = {s["id"]: s for s in admin.get("/api/skills").json()}
    assert skills["sonic"]["model"] == "claude-opus-5-5"
    admin.put("/api/admin/tools/sonic/model", json={"model": "claude-sonnet-5-5"})       # restore for other tests


def test_runner_env_auth_precedence(monkeypatch):
    from types import SimpleNamespace

    from platform_api import runner
    s, sk = SimpleNamespace(python="py"), SimpleNamespace(attachments=False)
    for k in ("PLATFORM_ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    e = runner.env(s, sk)
    assert "ANTHROPIC_API_KEY" not in e and "CLAUDE_CODE_OAUTH_TOKEN" not in e   # falls back to the login session
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "tok")
    e = runner.env(s, sk)
    assert e["CLAUDE_CODE_OAUTH_TOKEN"] == "tok" and "ANTHROPIC_API_KEY" not in e
    monkeypatch.setenv("PLATFORM_ANTHROPIC_API_KEY", "key")
    e = runner.env(s, sk)
    assert e["ANTHROPIC_API_KEY"] == "key" and "CLAUDE_CODE_OAUTH_TOKEN" not in e     # org key wins


def test_run_isolation_uses_a_per_chat_claude_config(monkeypatch, tmp_path):
    """RUN_ISOLATION=config: own config folder, explicit credential only, only the tool's MCP servers."""
    from dataclasses import replace
    from types import SimpleNamespace

    import pytest

    from platform_api import runner
    from platform_api.config import get_settings
    s = replace(get_settings(), run_isolation="config")
    for k in ("PLATFORM_ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(runner.RunError, match="no Claude credential"):
        runner.isolation(s, tmp_path, None)              # never fall back to the host's login
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "tok")
    iso = runner.isolation(s, tmp_path, "old-session")
    assert iso.config_dir == tmp_path / ".claude" and iso.config_dir.is_dir()
    assert iso.resume is None and "fresh session" in iso.notice     # the old session lives in the host config
    (iso.config_dir / "projects" / "x").mkdir(parents=True)
    (iso.config_dir / "projects" / "x" / "sess-2.jsonl").write_text("{}")
    assert runner.isolation(s, tmp_path, "sess-2").resume == "sess-2"
    e = runner.env(s, SimpleNamespace(attachments=False), iso.config_dir)
    assert e["CLAUDE_CONFIG_DIR"] == str(iso.config_dir) and e["CLAUDE_CODE_OAUTH_TOKEN"] == "tok"
    off = runner.isolation(get_settings(), tmp_path, "keep")         # pilot default: unchanged behaviour
    assert off.config_dir is None and off.resume == "keep"


def test_isolated_runs_load_only_the_tools_mcp_servers(app, env):
    from dataclasses import replace

    from platform_api import runner
    from platform_api.config import get_settings
    tool = app.state.skills["sonic"] if hasattr(app.state, "skills") else None
    if tool is None:
        from platform_api.tools import load_tools
        tool = load_tools(get_settings())["sonic"]
    s = replace(get_settings(), run_isolation="config")
    cmd = runner.command(tool, s, "p", env / "sys.md", env / "mcp.json", [], None, strict_mcp=True)
    assert "--strict-mcp-config" in cmd
    assert "--strict-mcp-config" not in runner.command(tool, s, "p", env / "sys.md", env / "mcp.json", [], None)
