"""Teams and roles: what members, team admins and super admins can and cannot do."""
import uuid


def _uid(client):
    return client.get("/api/me").json()["id"]


def _setup(client_for, tag):
    """A super admin, a team with an admin and a member, a second team, and someone still Unassigned."""
    boss = client_for("boss@unicommerce.com")
    ops = boss.post("/api/admin/teams", json={"name": f"Ops {tag}", "tools": ["oncall"]}).json()
    other = boss.post("/api/admin/teams", json={"name": f"Sales {tag}"}).json()
    lead, member, newbie, outsider = (client_for(f"{n}-{tag}@unicommerce.com") for n in ("lead", "member", "new", "out"))
    for c, team in ((lead, ops), (member, ops), (outsider, other)):
        assert boss.patch(f"/api/admin/users/{_uid(c)}", json={"teamId": team["id"]}).status_code == 200
    assert boss.patch(f"/api/admin/users/{_uid(lead)}", json={"role": "team_admin"}).status_code == 200
    return boss, ops, other, lead, member, newbie, outsider


def test_new_people_start_unassigned_with_open_tools_only(client_for):
    c = client_for(f"fresh-{uuid.uuid4().hex[:6]}@unicommerce.com")
    me = c.get("/api/me").json()
    assert me["team"]["name"] == "Unassigned" and me["team"]["system"] and me["role"] == "member"
    assert me["skills"] == ["qna"]
    assert c.get("/api/admin/teams").status_code == 403


def test_team_admin_sees_and_staffs_only_their_team(client_for):
    tag = uuid.uuid4().hex[:6]
    boss, ops, other, lead, member, newbie, outsider = _setup(client_for, tag)
    teams = lead.get("/api/admin/teams").json()
    assert [t["name"] for t in teams] == [f"Ops {tag}"]
    detail = lead.get(f"/api/admin/teams/{ops['id']}").json()
    assert {m["email"] for m in detail["members"]} == {f"lead-{tag}@unicommerce.com", f"member-{tag}@unicommerce.com"}
    assert f"new-{tag}@unicommerce.com" in {c["email"] for c in detail["candidates"]}
    assert lead.get(f"/api/admin/teams/{other['id']}").status_code == 403
    # pull someone from Unassigned, then send them back
    assert lead.post(f"/api/admin/teams/{ops['id']}/members", json={"userId": _uid(newbie)}).status_code == 200
    assert set(newbie.get("/api/me").json()["skills"]) == {"oncall", "qna"}
    assert lead.delete(f"/api/admin/teams/{ops['id']}/members/{_uid(newbie)}").status_code == 200
    assert newbie.get("/api/me").json()["team"]["name"] == "Unassigned"
    # cannot take people from another team, remove themselves, or touch other teams
    r = lead.post(f"/api/admin/teams/{ops['id']}/members", json={"userId": _uid(outsider)})
    assert r.status_code == 403 and "another team" in r.json()["detail"]
    assert lead.delete(f"/api/admin/teams/{ops['id']}/members/{_uid(lead)}").status_code == 400
    assert lead.post(f"/api/admin/teams/{other['id']}/members", json={"userId": _uid(newbie)}).status_code == 403
    # and nothing super-admin-only
    assert lead.post("/api/admin/teams", json={"name": f"Mine {tag}"}).status_code == 403
    assert lead.patch(f"/api/admin/teams/{ops['id']}", json={"tools": ["sonic"]}).status_code == 403
    assert lead.patch(f"/api/admin/users/{_uid(member)}", json={"role": "team_admin"}).status_code == 403
    assert lead.get("/api/admin/users").status_code == 403
    assert lead.get("/api/admin/usage").status_code == 403
    assert lead.get("/api/admin/audit").status_code == 403
    assert member.get(f"/api/admin/teams/{ops['id']}").status_code == 403


def test_team_usage_never_shows_chat_text(client_for):
    from tests.conftest import wait_run
    tag = uuid.uuid4().hex[:6]
    boss, ops, other, lead, member, newbie, outsider = _setup(client_for, tag)
    secret = f"customer refund for order SECRET-{tag}"
    cid = member.post("/api/conversations", json={"skillId": "oncall", "text": secret}).json()["id"]
    wait_run(member, cid)
    r = lead.get(f"/api/admin/teams/{ops['id']}/usage?days=7")
    assert r.status_code == 200
    body = r.json()
    assert body["total"]["runs"] >= 1 and any(ch["chatId"] == cid for ch in body["byChat"])
    assert secret not in r.text and f"SECRET-{tag}" not in r.text and "title" not in r.text
    assert lead.get(f"/api/admin/teams/{other['id']}/usage").status_code == 403
    assert secret not in boss.get("/api/admin/usage?days=7").text
    # the team admin can see the request their member made, but only a super admin decides
    member.post("/api/skills/sonic/request")
    reqs = lead.get("/api/admin/requests").json()
    assert reqs and all(x["user"]["teamId"] == ops["id"] for x in reqs)
    assert lead.post(f"/api/admin/requests/{reqs[0]['id']}", json={"decision": "grant_user"}).status_code == 403
    assert boss.post(f"/api/admin/requests/{reqs[0]['id']}", json={"decision": "grant_team"}).status_code == 200
    assert "sonic" in lead.get(f"/api/admin/teams/{ops['id']}").json()["tools"]


def test_super_admin_rules(client_for):
    tag = uuid.uuid4().hex[:6]
    boss, ops, other, lead, member, newbie, outsider = _setup(client_for, tag)
    boss_id = _uid(boss)
    # pinned super admin (SUPER_ADMIN_EMAILS / ADMIN_EMAILS) cannot be demoted or disabled by anyone
    second = client_for(f"second-{tag}@unicommerce.com")
    assert boss.patch(f"/api/admin/users/{_uid(second)}", json={"role": "super_admin"}).status_code == 200
    assert second.patch(f"/api/admin/users/{boss_id}", json={"role": "member"}).status_code == 400
    assert second.patch(f"/api/admin/users/{boss_id}", json={"disabled": True}).status_code == 400
    # Unassigned has no admins; moving a team admin to another team makes them a member
    assert boss.patch(f"/api/admin/users/{_uid(newbie)}", json={"role": "team_admin"}).status_code == 400
    assert boss.patch(f"/api/admin/users/{_uid(lead)}", json={"teamId": other["id"]}).json()["role"] == "member"
    # the system team cannot be renamed or deleted
    unassigned = next(t for t in boss.get("/api/admin/teams").json() if t["system"])
    assert boss.patch(f"/api/admin/teams/{unassigned['id']}", json={"name": "Lobby"}).status_code == 400
    assert boss.delete(f"/api/admin/teams/{unassigned['id']}").status_code == 400
    # deleting a team sends its members to Unassigned
    res = boss.delete(f"/api/admin/teams/{ops['id']}").json()
    assert res["movedToUnassigned"] >= 1
    assert member.get("/api/me").json()["team"]["name"] == "Unassigned"


def test_never_below_two_super_admins(monkeypatch):
    """With two active super admins, neither can be demoted or disabled; with three, one can."""
    import pytest
    from fastapi import HTTPException

    from platform_api.db import User
    from platform_api.services import users
    target = User(role="super_admin", disabled=False)
    monkeypatch.setattr(users, "_active_super_admins", lambda db: 2)
    with pytest.raises(HTTPException) as e:
        users._check_super_admin_floor(None, target)
    assert e.value.status_code == 409 and "at least 2" in e.value.detail
    monkeypatch.setattr(users, "_active_super_admins", lambda db: 3)
    users._check_super_admin_floor(None, target)                    # fine
    users._check_super_admin_floor(None, User(role="member"))       # not a super admin: no floor
