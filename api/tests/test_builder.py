"""Building tools: drafts, files, settings, private test chats, publishing, versions and rollback."""
import json
import uuid

import pytest

from tests.conftest import wait_run

SKILL = "# Returns helper\n\nAnswer questions about return orders step by step, citing the screen to use.\n"


def _uid(client):
    return client.get("/api/me").json()["id"]


def _team(boss, name):
    return next(t for t in boss.get("/api/admin/teams").json() if t["name"] == name)


@pytest.fixture
def ops(client_for):
    """A team with an admin and a member; returns (boss, team, admin, member, tool id)."""
    boss = client_for("boss@unicommerce.com")
    tag = uuid.uuid4().hex[:6]
    team = boss.post("/api/admin/teams", json={"name": f"Ops {tag}"}).json()
    admin, member = client_for(f"opsadmin-{tag}@unicommerce.com"), client_for(f"opsmember-{tag}@unicommerce.com")
    assert boss.patch(f"/api/admin/users/{_uid(admin)}", json={"teamId": team["id"], "role": "team_admin"}
                      ).status_code == 200
    assert boss.patch(f"/api/admin/users/{_uid(member)}", json={"teamId": team["id"]}).status_code == 200
    return boss, team, admin, member, f"returns-{tag}"


def test_only_admins_create_tools_and_only_for_their_team(ops, client_for):
    boss, team, admin, member, tid = ops
    assert member.post("/api/tools", json={"id": tid, "name": "Returns"}).status_code == 403
    loner = client_for(f"loner-{uuid.uuid4().hex[:6]}@unicommerce.com")
    assert loner.post("/api/tools", json={"id": tid, "name": "Returns"}).status_code == 403
    for bad in ("1x", "builder", "a", "re turns"):
        assert admin.post("/api/tools", json={"id": bad, "name": "Returns"}).status_code == 400
    out = admin.post("/api/tools", json={"id": tid, "name": "Returns helper", "teamId": 1}).json()
    assert out["ownerTeam"] == team["name"] and out["status"] == "draft"          # teamId ignored for team admins
    assert [f["path"] for f in out["draft"]["files"]] == [f"{tid}/SKILL.md"]
    assert admin.post("/api/tools", json={"id": tid, "name": "Again"}).status_code == 409
    # the draft is not a tool anyone can use yet, but its admins manage it
    assert tid not in [t["id"] for t in member.get("/api/skills").json()]
    managed = {t["id"]: t for t in admin.get("/api/tools/managed").json()["tools"]}
    assert managed[tid]["status"] == "draft" and managed[tid]["hasDraft"]
    other = client_for("boss@unicommerce.com")
    assert other.get(f"/api/tools/{tid}/draft").status_code == 200                # super admins see every tool
    assert member.get(f"/api/tools/{tid}/draft").status_code == 403


def test_files_are_text_only_and_skills_follow_the_folders(ops):
    boss, team, admin, member, tid = ops
    admin.post("/api/tools", json={"id": tid, "name": "Returns helper"})
    for path in ("../etc/passwd.md", "a/../b.md", "/abs.md", "tool.py", "x.zip", ".hidden.md", "a//b.md"):
        assert admin.put(f"/api/tools/{tid}/draft/files", json={"path": path, "content": "x"}).status_code == 400, path
    assert admin.put(f"/api/tools/{tid}/draft/files", json={"path": "a.md", "content": "bad\x00"}).status_code == 400
    out = admin.put(f"/api/tools/{tid}/draft/files", json={"path": "lookups/SKILL.md", "content": SKILL}).json()
    assert {s["name"] for s in out["draft"]["skills"]} == {tid, "lookups"}
    out = admin.put(f"/api/tools/{tid}/draft/files", json={"path": "lookups/screens.txt", "content": "Orders > Returns"}
                    ).json()
    assert len(out["draft"]["skills"]) == 2
    out = admin.delete(f"/api/tools/{tid}/draft/files", params={"path": f"{tid}/SKILL.md"}).json()
    assert [s["name"] for s in out["draft"]["skills"]] == ["lookups"]
    assert admin.delete(f"/api/tools/{tid}/draft/files", params={"path": "nope.md"}).status_code == 404


def test_draft_settings_and_connectors(ops):
    boss, team, admin, member, tid = ops
    admin.post("/api/tools", json={"id": tid, "name": "Returns helper"})
    out = admin.patch(f"/api/tools/{tid}/draft", json={"description": "Return orders, explained",
                                                       "starterPrompts": ["Why was RO-1 rejected?", " "],
                                                       "knowledge": "none", "effort": "low"}).json()["draft"]
    assert out["starterPrompts"] == ["Why was RO-1 rejected?"] and out["knowledge"] == "none"
    assert admin.patch(f"/api/tools/{tid}/draft", json={"knowledge": "all"}).status_code == 400
    assert admin.patch(f"/api/tools/{tid}/draft", json={"proposals": ["delete_everything"]}).status_code == 400
    r = admin.patch(f"/api/tools/{tid}/draft", json={"connectors": ["mysql-agent"]})     # approved for Tech only
    assert r.status_code == 400 and "Request them first" in r.json()["detail"]
    boss.post("/api/connectors/mysql-agent/approve", json={"teamIds": [_team(boss, "Tech")["id"], team["id"]],
                                                           "allowedTools": ["execute_query"]})
    out = admin.patch(f"/api/tools/{tid}/draft", json={"connectors": ["mysql-agent"]}).json()
    assert out["draft"]["connectors"] == ["mysql-agent"]
    assert {"id": "mysql-agent", "tools": ["execute_query"]} in out["availableConnectors"]


def test_publish_checks_then_freezes_a_version(ops, env, monkeypatch):
    from platform_api.services import claude_access
    boss, team, admin, member, tid = ops
    admin.post("/api/tools", json={"id": tid, "name": "Returns helper"})
    problems = admin.get(f"/api/tools/{tid}/draft").json()["draft"]["problems"]
    assert any("description" in p for p in problems) and any("Claude key" in p for p in problems)
    assert any("SKILL.md" in p for p in problems)                               # the template is too short
    r = admin.post(f"/api/tools/{tid}/publish", json={})
    assert r.status_code == 409
    admin.put(f"/api/tools/{tid}/draft/files", json={"path": f"{tid}/SKILL.md", "content": SKILL})
    admin.patch(f"/api/tools/{tid}/draft", json={"description": "Return orders, explained",
                                                 "starterPrompts": ["Why was RO-1 rejected?"]})
    monkeypatch.setattr(claude_access, "verify_org_key", lambda key: None)
    assert admin.put(f"/api/tools/{tid}/claude-key", json={"key": "sk-ant-api03-" + "r" * 40}).status_code == 200
    assert admin.patch(f"/api/tools/{tid}", json={"perUserCap": 2, "toolCap": 10}).status_code == 200
    admin.patch(f"/api/tools/{tid}/draft", json={"knowledge": "readwrite"})
    r = admin.post(f"/api/tools/{tid}/publish", json={})
    assert r.status_code == 409 and "super admin" in r.json()["detail"]
    admin.patch(f"/api/tools/{tid}/draft", json={"knowledge": "read"})
    # a private test chat on the draft, before anyone else can see the tool
    assert member.post("/api/conversations/tests", json={"skillId": tid, "text": "hi"}).status_code == 403
    r = admin.post("/api/conversations/tests", json={"skillId": tid, "text": "Why was RO-1 rejected?"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    data = wait_run(admin, cid)
    assert data["runs"][-1]["status"] == "done" and data["mode"] == "test"
    assert data["proposals"] == []        # this tool may not draft Jira comments, whatever the model calls
    ran = json.loads((env / "argv.jsonl").read_text().strip().splitlines()[-1])
    system = ran["argv"][ran["argv"].index("--append-system-prompt-file") + 1]
    assert "draft-" in " ".join(ran["argv"]) and ran["key_last4"] == "rrrr" and system
    assert member.get(f"/api/conversations/{cid}").status_code == 404           # private
    out = admin.post(f"/api/tools/{tid}/publish", json={"grantTeam": True}).json()
    assert out == {"id": tid, "version": 1}
    skills = {t["id"]: t for t in member.get("/api/skills").json()}
    assert skills[tid]["granted"] and skills[tid]["starterPrompts"] == ["Why was RO-1 rejected?"]
    assert skills[tid]["description"] == "Return orders, explained" and skills[tid]["version"] == 1
    # the test chat's draft is gone; the chat says so instead of running the published tool
    r = admin.post(f"/api/conversations/{cid}/messages", json={"text": "again"})
    assert r.status_code == 409 and "no draft" in r.json()["detail"]
    # members use it
    mcid = member.post("/api/conversations", json={"skillId": tid, "text": "Why was RO-1 rejected?"}).json()["id"]
    assert wait_run(member, mcid)["runs"][-1]["status"] == "done"


def test_editing_publishing_and_rolling_back(ops, monkeypatch):
    from platform_api.services import claude_access
    boss, team, admin, member, tid = ops
    monkeypatch.setattr(claude_access, "verify_org_key", lambda key: None)
    admin.post("/api/tools", json={"id": tid, "name": "Returns helper"})
    admin.put(f"/api/tools/{tid}/draft/files", json={"path": f"{tid}/SKILL.md", "content": SKILL})
    admin.patch(f"/api/tools/{tid}/draft", json={"description": "Return orders, explained"})
    admin.patch(f"/api/tools/{tid}", json={"claudeMode": "user_login"})
    assert admin.post(f"/api/tools/{tid}/publish", json={"grantTeam": True}).json()["version"] == 1
    assert admin.post(f"/api/tools/{tid}/publish", json={}).status_code == 409          # no draft now
    out = admin.post(f"/api/tools/{tid}/draft").json()
    assert out["draft"]["version"] == 2 and out["currentVersion"] == 1
    assert admin.post(f"/api/tools/{tid}/draft").json()["draft"]["version"] == 2       # the same draft
    admin.put(f"/api/tools/{tid}/draft/files", json={"path": f"{tid}/SKILL.md", "content": SKILL + "\nVersion two.\n"})
    admin.patch(f"/api/tools/{tid}/draft", json={"name": "Returns helper 2"})
    assert next(t for t in member.get("/api/skills").json() if t["id"] == tid)["name"] == "Returns helper"  # not yet
    assert admin.post(f"/api/tools/{tid}/publish", json={}).json()["version"] == 2
    skills = {t["id"]: t for t in member.get("/api/skills").json()}
    assert skills[tid]["name"] == "Returns helper 2" and skills[tid]["version"] == 2
    versions = admin.get(f"/api/tools/{tid}/versions").json()
    assert [(v["number"], v["current"]) for v in versions] == [(2, True), (1, False)]
    assert admin.post(f"/api/tools/{tid}/versions/9/restore").status_code == 404
    assert member.post(f"/api/tools/{tid}/versions/1/restore").status_code == 403
    assert admin.post(f"/api/tools/{tid}/versions/1/restore").json()["changed"] is True
    assert next(t for t in member.get("/api/skills").json() if t["id"] == tid)["version"] == 1
    # a draft can be discarded; a tool never published goes with it
    admin.post(f"/api/tools/{tid}/draft")
    assert admin.delete(f"/api/tools/{tid}/draft").json() == {"deleted": False, "id": tid}
    other = f"{tid}-x"
    admin.post("/api/tools", json={"id": other, "name": "Scratch"})
    assert admin.delete(f"/api/tools/{other}/draft").json() == {"deleted": True}
    assert admin.get(f"/api/tools/{other}/draft").status_code == 404


def test_builder_chats_edit_the_draft_through_the_run(ops, env, monkeypatch):
    from fastapi.testclient import TestClient

    from platform_api.db import Conversation, Run, SessionLocal, ToolRow
    from platform_api.main import app
    from platform_api.services import claude_access
    from platform_api.services.runs import hash_token
    boss, team, admin, member, tid = ops
    monkeypatch.setattr(claude_access, "verify_org_key", lambda key: None)
    admin.post("/api/tools", json={"id": tid, "name": "Returns helper"})
    # the builder runs on its own key (set by Tech's admins or a super admin); members cannot start it
    assert "builder" not in [t["id"] for t in admin.get("/api/skills").json()]
    assert admin.post("/api/conversations", json={"skillId": "builder", "text": "hi"}).status_code == 404
    assert member.post("/api/conversations/builds", json={"skillId": tid, "text": "hi"}).status_code == 403
    with SessionLocal() as db:
        had_key = db.get(ToolRow, "builder").claude_key_enc
    if not had_key:
        r = admin.post("/api/conversations/builds", json={"skillId": tid, "text": "hi"})
        assert r.status_code == 409 and "no Claude key" in r.json()["detail"]
        assert boss.put("/api/tools/builder/claude-key", json={"key": "sk-ant-api03-" + "b" * 40}).status_code == 200
    r = admin.post("/api/conversations/builds", json={"skillId": tid, "text": "Build a returns helper"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    data = wait_run(admin, cid)
    assert data["runs"][-1]["status"] == "done" and data["mode"] == "build" and data["targetToolId"] == tid
    ran = json.loads((env / "argv.jsonl").read_text().strip().splitlines()[-1])
    allowed = ran["argv"][ran["argv"].index("--allowedTools") + 1]
    assert "mcp__platform__draft_write_file" in allowed and ran["key_last4"] and not ran["token_last4"]
    # the draft tools act as the person chatting, with the editor's checks
    with SessionLocal() as db:
        conv = db.get(Conversation, cid)
        run = Run(conversation_id=cid, user_id=conv.user_id, skill_id="builder", status="running",
                  token_hash=hash_token(f"tok-{tid}"))
        db.add(run)
        db.commit()
        run_id = run.id
    h = {"X-Run-Token": f"tok-{tid}"}
    with TestClient(app) as c:
        assert c.post("/internal/builder/get", headers={"X-Run-Token": "nope"}, json={}).status_code == 403
        text = c.post("/internal/builder/get", headers=h, json={}).json()["text"]
        assert f"Tool id: {tid}" in text and "Still stops publishing" in text and "SKILL.md" in text
        assert c.post("/internal/builder/write", headers=h, json={"path": f"{tid}/SKILL.md", "content": SKILL}
                      ).json()["text"] == f"Saved {tid}/SKILL.md."
        assert c.post("/internal/builder/write", headers=h, json={"path": "run.py", "content": "x"}
                      ).json()["text"].startswith("Not changed")
        assert c.post("/internal/builder/update", headers=h, json={"description": "Return orders",
                                                                   "connectors": ["no-such"]}).json()["text"] \
            .startswith("Not changed")
        assert c.post("/internal/builder/update", headers=h, json={"description": "Return orders"}
                      ).json()["text"] == "Settings saved."
    draft = admin.get(f"/api/tools/{tid}/draft").json()["draft"]
    assert draft["description"] == "Return orders" and any(f["content"] == SKILL for f in draft["files"])
    # the chat's person losing the right to manage the tool stops the builder too
    assert boss.patch(f"/api/admin/users/{_uid(admin)}", json={"role": "member"}).status_code == 200
    with TestClient(app) as c:
        r = c.post("/internal/builder/get", headers=h, json={})
        assert "Not changed" in r.json()["text"] and "own" in r.json()["text"]
    with SessionLocal() as db:
        db.get(Run, run_id).status = "done"
        db.commit()


def test_builder_tools_are_only_for_the_builder():
    from pathlib import Path
    from types import SimpleNamespace

    from platform_api import runner
    from platform_api.config import get_settings
    from platform_api.tools import Tool
    s = get_settings()
    base = dict(id="t", name="T", mark="T", description="", skills=(), files_dir=Path("."), repos=(), mcp_servers=(),
                mcp_tools=(), atlassian_read=False, attachments=False, proposals=(), knowledge="none")
    for kind, expect in (("tool", False), ("builder", True)):
        cmd = runner.command(Tool(**base, kind=kind), s, "p", "sys", "mcp", [], None)
        allowed, blocked = cmd[cmd.index("--allowedTools") + 1], cmd[cmd.index("--disallowedTools") + 1]
        assert ("mcp__platform__draft_get" in allowed) is expect and ("mcp__platform__draft_get" in blocked) is not expect
        assert "mcp__platform__kb_search" in blocked and "mcp__platform__kb_search" not in allowed   # knowledge: none
    assert SimpleNamespace


def test_the_builder_follows_the_release(app):
    from platform_api.db import SessionLocal, ToolRow, ToolVersion
    from platform_api.services import tool_import
    with SessionLocal() as db:
        row = db.get(ToolRow, "builder")
        assert row.kind == "builder" and row.owner_team.name == "Tech" and row.claude_mode == "org_key"
        assert tool_import.ensure_builder(db) is None                     # unchanged release: no new version
        v = db.get(ToolVersion, row.current_version_id)
        assert "draft_get" in v.files["SKILL.md"]


def test_exporting_a_built_tool_round_trips_through_publish(ops, env, monkeypatch):
    import yaml

    from platform_api.config import get_settings
    from platform_api.db import SessionLocal
    from platform_api.services.tool_import import export_to_files, main, publish_from_files
    from platform_api.tools import load_tools
    boss, team, admin, member, tid = ops
    admin.post("/api/tools", json={"id": tid, "name": "Returns helper"})
    admin.put(f"/api/tools/{tid}/draft/files", json={"path": f"{tid}/SKILL.md", "content": SKILL})
    admin.put(f"/api/tools/{tid}/draft/files", json={"path": "lookups/SKILL.md", "content": SKILL + "Lookups.\n"})
    admin.put(f"/api/tools/{tid}/draft/files", json={"path": "lookups/screens.txt", "content": "Orders > Returns"})
    admin.patch(f"/api/tools/{tid}/draft", json={"description": "Return orders, explained", "knowledge": "none",
                                                 "starterPrompts": ["Why was RO-1 rejected?"]})
    admin.patch(f"/api/tools/{tid}", json={"claudeMode": "user_login"})
    with SessionLocal() as db, pytest.raises(KeyError, match="never been published"):
        export_to_files(db, get_settings(), tid)
    assert admin.post(f"/api/tools/{tid}/publish", json={}).json()["version"] == 1
    s = get_settings()
    with SessionLocal() as db:
        out = export_to_files(db, s, tid)
        assert out.version == 1 and set(out.written) == {f"{tid}/SKILL.md", "lookups/SKILL.md", "lookups/screens.txt",
                                                          f"{tid}.yaml"}
        assert export_to_files(db, s, tid).written == []                     # nothing changed: nothing rewritten
    doc = yaml.safe_load((env / "tools" / f"{tid}.yaml").read_text())
    assert doc["skills"] == [{"name": "lookups", "path": f"${{PLAYBOOKS_DIR}}/{tid}/lookups"},
                             {"name": tid, "path": f"${{PLAYBOOKS_DIR}}/{tid}/{tid}"}]
    assert doc["knowledge"] == "none" and doc["starter_prompts"] == ["Why was RO-1 rejected?"]
    assert not {"claude_mode", "claude_key", "per_user_monthly_cap", "tool_monthly_cap", "allowed_models",
                "owner_team", "everyone"} & set(doc)                                     # app settings stay in the app
    assert load_tools(s)[tid].available
    # a manifest someone has annotated by hand is kept as long as it says the same thing
    manifest = env / "tools" / f"{tid}.yaml"
    manifest.write_text("# Reviewed by tech.\n" + manifest.read_text().replace("effort: medium", "effort: medium   # ok"))
    with SessionLocal() as db:
        assert f"{tid}.yaml" in export_to_files(db, s, tid).unchanged
    assert manifest.read_text().startswith("# Reviewed by tech.")
    with SessionLocal() as db:
        assert publish_from_files(db, s, tid) is None                         # the export is the live version
    # a stray file is listed, and deleted only with --prune
    stray = env / "playbooks" / tid / "old.md"
    stray.write_text("old")
    with SessionLocal() as db:
        assert export_to_files(db, s, tid).extra == ["old.md"] and stray.exists()
    assert main(["export", tid, "--prune"]) == 0 and not stray.exists()
    assert main(["export", "builder"]) == 1 and main(["export", "nope"]) == 1
