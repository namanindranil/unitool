"""Managing a tool: settings by its owning team's admins, grants, admin-to-admin shares, and the chat's model."""
import json
import uuid

from tests.conftest import wait_run


def _uid(client):
    return client.get("/api/me").json()["id"]


def _team(boss, name):
    return next(t for t in boss.get("/api/admin/teams").json() if t["name"] == name)


def _put_in(boss, client, team_id, role="member"):
    assert boss.patch(f"/api/admin/users/{_uid(client)}", json={"teamId": team_id, "role": role}).status_code == 200


def _granted(client, tool_id):
    return next(t for t in client.get("/api/skills").json() if t["id"] == tool_id)["granted"]


def test_owning_team_admins_change_a_tools_settings(client_for, env):
    boss = client_for("boss@unicommerce.com")
    tag = uuid.uuid4().hex[:6]
    tech_lead, product_lead, eng = (client_for(f"{n}-{tag}@unicommerce.com") for n in ("tl", "pl", "eng"))
    _put_in(boss, tech_lead, _team(boss, "Tech")["id"], "team_admin")
    _put_in(boss, product_lead, _team(boss, "Product")["id"], "team_admin")
    _put_in(boss, eng, _team(boss, "Tech")["id"])
    managed = {t["id"] for t in tech_lead.get("/api/tools/managed").json()["tools"]}
    assert managed == {"oncall", "qna", "kapture-assistant"}                                  # Tech owns these; Product owns sonic
    assert {t["id"] for t in product_lead.get("/api/tools/managed").json()["tools"]} == {"sonic"}
    assert eng.get("/api/tools/managed").json()["tools"] == []
    try:
        r = tech_lead.patch("/api/tools/oncall", json={"allowedModels": ["claude-opus-5-5"], "perUserCap": 7,
                                                       "toolCap": 60})
        assert r.status_code == 200 and set(r.json()["changed"]) == {"allowed_models", "per_user_monthly_cap",
                                                                      "tool_monthly_cap"}
        oncall = next(t for t in eng.get("/api/skills").json() if t["id"] == "oncall")
        assert oncall["models"] == [oncall["model"], "claude-opus-5-5"] and oncall["budget"]["userCap"] == 7
        assert tech_lead.patch("/api/tools/oncall", json={"perUserCap": 70}).status_code == 400   # above the tool cap
        assert tech_lead.patch("/api/tools/oncall", json={"claudeMode": "god"}).status_code == 400
        assert tech_lead.patch("/api/tools/oncall", json={"defaultModel": "gpt-9"}).status_code == 400
        assert tech_lead.patch("/api/tools/oncall", json={"everyone": True}).status_code == 403   # super admins only
        assert product_lead.patch("/api/tools/oncall", json={"toolCap": 1}).status_code == 403
        assert eng.patch("/api/tools/oncall", json={"toolCap": 1}).status_code == 403
        history = boss.get("/api/admin/tools/history").json()
        assert any(h["toolId"] == "oncall" and h["field"] == "per_user_monthly_cap" and h["to"] == "7.0"
                   for h in history)
        # a person picks another allowed model for their chat; others are refused
        bad = eng.post("/api/conversations", json={"skillId": "oncall", "text": "hi", "model": "claude-haiku-5-5"})
        assert bad.status_code == 400
        cid = eng.post("/api/conversations", json={"skillId": "oncall", "text": "hi",
                                                   "model": "claude-opus-5-5"}).json()["id"]
        wait_run(eng, cid)
        argv = json.loads((env / "argv.jsonl").read_text().strip().splitlines()[-1])["argv"]
        assert argv[argv.index("--model") + 1] == "claude-opus-5-5"
        assert eng.get(f"/api/conversations/{cid}").json()["model"] == "claude-opus-5-5"
        assert eng.put(f"/api/conversations/{cid}/model", json={"model": "claude-haiku-5-5"}).status_code == 400
    finally:
        boss.patch("/api/tools/oncall", json={"allowedModels": [], "perUserCap": 5, "toolCap": 40})


def test_owning_team_admins_grant_only_inside_their_team(client_for):
    boss = client_for("boss@unicommerce.com")
    tag = uuid.uuid4().hex[:6]
    lead, mate, outsider = (client_for(f"{n}-{tag}@unicommerce.com") for n in ("lead", "mate", "out"))
    _put_in(boss, lead, _team(boss, "Tech")["id"], "team_admin")
    sales = boss.post("/api/admin/teams", json={"name": f"Sales {tag}"}).json()
    _put_in(boss, outsider, sales["id"])
    # sonic is Product's tool, granted to Tech: a Tech admin cannot manage it
    assert lead.put(f"/api/tools/sonic/grants/people/{_uid(mate)}", json={"on": True}).status_code == 403
    # mate is Unassigned: not in the lead's team
    assert lead.put(f"/api/tools/oncall/grants/people/{_uid(mate)}", json={"on": True}).status_code == 403
    assert lead.post(f"/api/admin/teams/{_team(boss, 'Tech')['id']}/members", json={"userId": _uid(mate)}
                     ).status_code == 200
    assert lead.put(f"/api/tools/oncall/grants/teams/{sales['id']}", json={"on": True}).status_code == 403
    assert lead.put(f"/api/tools/oncall/grants/people/{_uid(outsider)}", json={"on": True}).status_code == 403
    assert boss.put(f"/api/tools/oncall/grants/teams/{sales['id']}", json={"on": True}).status_code == 200
    assert _granted(outsider, "oncall")
    assert boss.put(f"/api/tools/oncall/grants/teams/{sales['id']}", json={"on": False}).status_code == 200
    assert not _granted(outsider, "oncall")


def test_sharing_goes_from_one_admin_to_another(client_for):
    boss = client_for("boss@unicommerce.com")
    tag = uuid.uuid4().hex[:6]
    tech_lead, sales_lead, sales_lead2, rep, rep2 = (
        client_for(f"{n}-{tag}@unicommerce.com") for n in ("tl", "sl", "sl2", "rep", "rep2"))
    _put_in(boss, tech_lead, _team(boss, "Tech")["id"], "team_admin")
    sales = boss.post("/api/admin/teams", json={"name": f"Sales {tag}"}).json()
    _put_in(boss, sales_lead, sales["id"], "team_admin")
    _put_in(boss, sales_lead2, sales["id"], "team_admin")
    _put_in(boss, rep, sales["id"])
    _put_in(boss, rep2, sales["id"])
    assert tech_lead.post("/api/tools/oncall/shares", json={"toUserId": _uid(rep)}).status_code == 400  # not an admin
    # the dropdown lists teams and whether each has the tool; a team with several admins needs one chosen
    targets = {x["name"]: x for x in tech_lead.get("/api/tools/oncall/share-targets").json()}
    assert targets["Tech"]["access"] == "owner" and not targets["Tech"]["canShare"]
    assert targets[f"Sales {tag}"]["access"] == "none" and targets[f"Sales {tag}"]["canShare"]
    assert len(targets[f"Sales {tag}"]["admins"]) == 2
    r = tech_lead.post("/api/tools/oncall/shares", json={"toTeamId": sales["id"]})
    assert r.status_code == 400 and "several admins" in r.json()["detail"]
    assert tech_lead.post("/api/tools/oncall/shares", json={}).status_code == 400
    share = tech_lead.post("/api/tools/oncall/shares", json={"toUserId": _uid(sales_lead)}).json()
    assert share["status"] == "pending" and share["team"]["name"] == f"Sales {tag}"
    pending = {x["name"]: x for x in tech_lead.get("/api/tools/oncall/share-targets").json()}[f"Sales {tag}"]
    assert pending["access"] == "pending" and pending["shareWith"]["id"] == _uid(sales_lead) and not pending["canShare"]
    assert tech_lead.post("/api/tools/oncall/shares", json={"toUserId": _uid(sales_lead2)}).status_code == 409
    # only the named admin sees and decides it; nothing can be granted before it is accepted
    assert [s["id"] for s in sales_lead2.get("/api/shares").json()] == []
    assert sales_lead2.post(f"/api/shares/{share['id']}/decision", json={"accept": True}).status_code == 404
    assert sales_lead.put(f"/api/shares/{share['id']}/team", json={"on": True}).status_code == 409
    assert sales_lead.post(f"/api/shares/{share['id']}/decision", json={"accept": True}).json()["status"] == "accepted"
    assert not _granted(rep, "oncall")
    # any admin of the receiving team then grants it to members, and can only lower the cap
    assert sales_lead2.put(f"/api/shares/{share['id']}/people/{_uid(rep)}", json={"on": True}).status_code == 200
    assert sales_lead.put(f"/api/shares/{share['id']}/people/{_uid(tech_lead)}", json={"on": True}).status_code == 403
    assert _granted(rep, "oncall") and not _granted(rep2, "oncall")
    assert sales_lead.put(f"/api/shares/{share['id']}/cap", json={"teamCap": 9}).status_code == 400
    assert sales_lead.put(f"/api/shares/{share['id']}/cap", json={"teamCap": 2}).status_code == 200
    oncall = next(t for t in rep.get("/api/skills").json() if t["id"] == "oncall")
    assert oncall["budget"]["userCap"] == 2
    assert sales_lead.put(f"/api/shares/{share['id']}/team", json={"on": True}).status_code == 200
    assert _granted(rep2, "oncall")
    settings = next(t for t in tech_lead.get("/api/tools/managed").json()["tools"] if t["id"] == "oncall")
    assert any(t["viaShare"] == share["id"] for t in settings["teams"])
    assert any(p["id"] == _uid(rep) and p["viaShare"] == share["id"] for p in settings["people"])
    # moving to another team takes away what came through this team's share
    rep3 = client_for(f"rep3-{tag}@unicommerce.com")
    _put_in(boss, rep3, sales["id"])
    assert sales_lead.put(f"/api/shares/{share['id']}/people/{_uid(rep3)}", json={"on": True}).status_code == 200
    _put_in(boss, rep3, _team(boss, "Product")["id"])
    from platform_api.db import SessionLocal, UserSkill
    with SessionLocal() as db:
        assert db.get(UserSkill, (_uid(rep3), "oncall")) is None
    # revoking removes every grant made through the share
    assert sales_lead.delete(f"/api/tools/oncall/shares/{share['id']}").status_code == 403
    assert tech_lead.delete(f"/api/tools/oncall/shares/{share['id']}").json()["status"] == "revoked"
    assert not _granted(rep, "oncall") and not _granted(rep2, "oncall")
    assert sales_lead.put(f"/api/shares/{share['id']}/team", json={"on": True}).status_code == 409


def test_sharing_with_a_team_that_has_one_admin_or_none(client_for):
    boss = client_for("boss@unicommerce.com")
    tag = uuid.uuid4().hex[:6]
    tech_lead, solo = client_for(f"tl1-{tag}@unicommerce.com"), client_for(f"solo-{tag}@unicommerce.com")
    _put_in(boss, tech_lead, _team(boss, "Tech")["id"], "team_admin")
    one = boss.post("/api/admin/teams", json={"name": f"Finance {tag}"}).json()
    empty = boss.post("/api/admin/teams", json={"name": f"Legal {tag}"}).json()
    _put_in(boss, solo, one["id"], "team_admin")
    targets = {x["name"]: x for x in tech_lead.get("/api/tools/oncall/share-targets").json()}
    assert not targets[f"Legal {tag}"]["canShare"] and targets[f"Legal {tag}"]["admins"] == []
    r = tech_lead.post("/api/tools/oncall/shares", json={"toTeamId": empty["id"]})
    assert r.status_code == 400 and "no team admin" in r.json()["detail"]
    share = tech_lead.post("/api/tools/oncall/shares", json={"toTeamId": one["id"]}).json()
    assert share["to"]["id"] == _uid(solo) and share["team"]["name"] == f"Finance {tag}"
    tech_lead.delete(f"/api/tools/oncall/shares/{share['id']}")
