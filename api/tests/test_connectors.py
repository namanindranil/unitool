"""Connectors: requests by team admins, registry pins, inspection, review per team, and what runs receive."""
import uuid

import pytest


def _uid(client):
    return client.get("/api/me").json()["id"]


def _team(boss, name):
    return next(t for t in boss.get("/api/admin/teams").json() if t["name"] == name)


def _fake_server():
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations
    srv = MCPServer("fake-linear")

    @srv.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def list_issues(query: str) -> str:
        """Search issues."""
        return query

    @srv.tool(annotations=ToolAnnotations(destructiveHint=True))
    def delete_issue(issue_id: str) -> str:
        """Delete an issue."""
        return issue_id

    @srv.tool()
    def create_issue(title: str) -> str:
        """Create an issue."""
        return title
    return srv


@pytest.fixture
def lead(client_for):
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"lead-{uuid.uuid4().hex[:6]}@unicommerce.com")
    assert boss.patch(f"/api/admin/users/{_uid(c)}", json={"teamId": _team(boss, "Tech")["id"], "role": "team_admin"}
                      ).status_code == 200
    return boss, c


def test_platform_connectors_are_seeded_for_the_teams_that_use_them(client_for):
    boss = client_for("boss@unicommerce.com")
    rows = {c["id"]: c for c in boss.get("/api/connectors").json()}
    assert rows["mysql-agent"]["status"] == "approved" and rows["mysql-agent"]["kind"] == "host"
    assert {t["name"] for t in rows["mysql-agent"]["teams"]} >= {"Tech"}
    assert "execute_query" in rows["mysql-agent"]["allowedTools"]


def test_requests_are_checked(lead, monkeypatch):
    from platform_api.services import connector_admin
    boss, c = lead
    member = None
    base = {"purpose": "Read Linear issues", "kind": "remote"}
    bad_urls = ["http://mcp.linear.app/sse", "https://10.0.0.5/mcp", "https://localhost/mcp", "https://box.local/mcp",
                "https://user:pw@mcp.linear.app/mcp", "https://intranet/mcp"]
    for url in bad_urls:
        assert c.post("/api/connectors", json={**base, "id": "linear", "url": url}).status_code == 400, url
    assert c.post("/api/connectors", json={**base, "id": "Platform", "url": "https://mcp.linear.app/mcp"}).status_code == 400
    assert c.post("/api/connectors", json={**base, "id": "platform", "url": "https://mcp.linear.app/mcp"}).status_code == 400
    assert c.post("/api/connectors", json={**base, "id": "linear", "url": "https://mcp.linear.app/mcp",
                                           "credentialKind": "env", "credentialName": "TOKEN"}).status_code == 400
    # packages: exact versions only, and the registry's hash is recorded
    pkg = {"purpose": "Notion pages", "kind": "npm", "package": "@notionhq/notion-mcp-server"}
    for version in ("^1.2.0", "latest", "1", "~1.2"):
        assert c.post("/api/connectors", json={**pkg, "id": "notion", "version": version}).status_code == 400
    seen = []
    monkeypatch.setattr(connector_admin, "registry_hash", lambda k, p, v: seen.append((k, p, v)) or "sha512-abc")
    r = c.post("/api/connectors", json={**pkg, "id": "notion", "version": "1.8.1", "credentialKind": "env",
                                        "credentialName": "NOTION_TOKEN"})
    assert r.status_code == 200 and r.json()["integrity"] == "sha512-abc" and r.json()["status"] == "requested"
    assert seen == [("npm", "@notionhq/notion-mcp-server", "1.8.1")]
    assert c.post("/api/connectors", json={**pkg, "id": "notion", "version": "1.8.2"}).status_code == 409
    assert member is None


def test_review_inspect_approve_and_run_config(lead, monkeypatch):
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal
    from platform_api.security import Vault
    from platform_api.services import connector_admin
    boss, c = lead
    cid = f"lin-{uuid.uuid4().hex[:6]}"
    r = c.post("/api/connectors", json={"id": cid, "name": "Linear", "purpose": "Read issues", "kind": "remote",
                                        "url": "https://mcp.linear.app/mcp", "credentialKind": "header",
                                        "credentialName": "Authorization"})
    assert r.status_code == 200
    # team admins cannot review
    for path in ("inspect", "retire"):
        assert c.post(f"/api/connectors/{cid}/{path}").status_code == 403
    assert c.post(f"/api/connectors/{cid}/approve", json={"teamIds": [], "allowedTools": ["x"]}).status_code == 403
    assert c.put(f"/api/connectors/{cid}/credential", json={"value": "Bearer x"}).status_code == 403
    # approving before inspecting is refused
    tech = _team(boss, "Tech")["id"]
    assert boss.post(f"/api/connectors/{cid}/approve", json={"teamIds": [tech], "allowedTools": ["list_issues"]}
                     ).status_code == 409
    assert boss.put(f"/api/connectors/{cid}/credential", json={"value": "Bearer lin_secret_9Z9Z"}).json()["credential"] \
        == {"kind": "header", "name": "Authorization", "set": True, "last4": "9Z9Z"}
    monkeypatch.setattr(connector_admin, "_inspect_params", lambda s, row, cred: _fake_server())
    out = boss.post(f"/api/connectors/{cid}/inspect").json()
    assert {t["name"] for t in out["discoveredTools"]} == {"list_issues", "delete_issue", "create_issue"}
    assert out["allowedTools"] == ["list_issues"] and out["inspectError"] == ""     # read-only tools start ticked
    assert boss.post(f"/api/connectors/{cid}/approve", json={"teamIds": [tech], "allowedTools": ["nope"]}
                     ).status_code == 400
    out = boss.post(f"/api/connectors/{cid}/approve", json={"teamIds": [tech], "allowedTools":
                                                            ["list_issues", "create_issue"]}).json()
    assert out["status"] == "approved" and [t["name"] for t in out["teams"]] == ["Tech"]
    # the team admin sees it as approved for their team, without the secret
    mine = next(x for x in c.get("/api/connectors").json() if x["id"] == cid)
    assert mine["credential"]["set"] and "lin_secret" not in str(mine)
    with SessionLocal() as db:
        configs, allowed = connector_admin.run_servers(db, Vault.from_settings(get_settings()), (cid, "mysql-agent"))
        assert configs[cid] == {"type": "http", "url": "https://mcp.linear.app/mcp",
                                "headers": {"Authorization": "Bearer lin_secret_9Z9Z"}}
        assert "mysql-agent" not in configs and "execute_query" in allowed["mysql-agent"]
        assert allowed[cid] == {"list_issues", "create_issue"}
    # retiring takes it away from runs at once
    boss.post(f"/api/connectors/{cid}/retire")
    with SessionLocal() as db:
        configs, allowed = connector_admin.run_servers(db, Vault.from_settings(get_settings()), (cid,))
        assert configs == {} and allowed[cid] == set()


def test_runs_drop_unapproved_connectors_and_unticked_tools():
    from pathlib import Path

    from platform_api.tools import Tool
    from platform_api.worker import with_approved_connectors
    tool = Tool(id="t", name="T", mark="T", description="", skills=(), files_dir=Path("."), repos=(),
                mcp_servers=("lin", "gone", "kapture"), atlassian_read=False, attachments=False, proposals=(),
                mcp_tools=("mcp__lin__list_issues", "mcp__lin__delete_issue", "mcp__gone__x", "mcp__kapture__get"))
    out = with_approved_connectors(tool, {"lin": {"list_issues"}, "gone": set()})
    assert out.mcp_servers == ("lin", "kapture")
    assert out.mcp_tools == ("mcp__lin__list_issues", "mcp__kapture__get")


def test_remote_servers_can_run_in_containers():
    from platform_api.connectors import packaged
    assert packaged(("lin",), remote=("lin",)) and not packaged(("lin",)) and not packaged(("mysql-agent",))


def test_inspect_failures_are_shown(lead, monkeypatch):
    from platform_api.services import connector_admin
    boss, c = lead
    cid = f"bad-{uuid.uuid4().hex[:6]}"
    c.post("/api/connectors", json={"id": cid, "purpose": "x", "kind": "remote", "url": "https://mcp.example.com/mcp"})

    def boom(server):
        raise ConnectionError("refused")
    monkeypatch.setattr(connector_admin, "list_tools_of", boom)
    out = boss.post(f"/api/connectors/{cid}/inspect").json()
    assert "refused" in out["inspectError"] and out["discoveredTools"] == []
    assert boss.post(f"/api/connectors/{cid}/reject", json={"note": "unknown vendor"}).json()["status"] == "rejected"
    assert boss.post(f"/api/connectors/{cid}/approve", json={"teamIds": [], "allowedTools": ["x"]}).status_code == 409
