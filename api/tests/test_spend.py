"""Monthly spend caps (per person, per tool), run budgets and requests for more."""
import json
import uuid
from datetime import datetime, timezone

from tests.conftest import wait_run


def _uid(client):
    return client.get("/api/me").json()["id"]


def _tool(client, tool_id):
    return next(t for t in client.get("/api/skills").json() if t["id"] == tool_id)


def _into_tech(boss, client, role="member"):
    tech = next(t for t in boss.get("/api/admin/teams").json() if t["name"] == "Tech")
    assert boss.patch(f"/api/admin/users/{_uid(client)}", json={"teamId": tech["id"], "role": role}).status_code == 200


def test_months_start_on_the_first_in_india():
    from platform_api.services.spend import month_start, next_reset
    utc = timezone.utc
    # 00:30 on 1 January in India is still 31 December in UTC
    at = datetime(2026, 12, 31, 19, 0, tzinfo=utc)
    assert month_start(at) == datetime(2026, 12, 31, 18, 30, tzinfo=utc)
    assert next_reset(at) == datetime(2027, 1, 31, 18, 30, tzinfo=utc)
    at = datetime(2026, 12, 31, 18, 0, tzinfo=utc)        # 23:30 on 31 December in India
    assert month_start(at) == datetime(2026, 11, 30, 18, 30, tzinfo=utc)


def test_runs_get_a_hard_budget_and_stop_at_the_cap(client_for, env):
    from platform_api.db import Run, SessionLocal
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"spender-{uuid.uuid4().hex[:6]}@unicommerce.com")
    _into_tech(boss, c)
    b = _tool(c, "oncall")["budget"]
    assert b["userCap"] == 5 and b["toolCap"] == 40 and not b["warning"] and b["resetsAt"]
    cid = c.post("/api/conversations", json={"skillId": "oncall", "text": "first"}).json()["id"]
    assert wait_run(c, cid)["runs"][-1]["status"] == "done"
    argv = json.loads((env / "argv.jsonl").read_text().strip().splitlines()[-1])["argv"]
    budget = float(argv[argv.index("--max-budget-usd") + 1])
    assert 0 < budget <= 3                                   # what is left, limited per run
    # spend most of the month's $5: the warning shows, then nothing is left
    with SessionLocal() as db:
        run = db.query(Run).filter_by(conversation_id=cid).one()
        run.cost_usd = 4.2
        db.commit()
    assert _tool(c, "oncall")["budget"]["warning"] is True
    with SessionLocal() as db:
        db.query(Run).filter_by(conversation_id=cid).one().cost_usd = 5.0
        db.commit()
    r = c.post(f"/api/conversations/{cid}/messages", json={"text": "again"})
    assert r.status_code == 409 and "used your $5" in r.json()["detail"]
    # an admin of the owning team raises this person's cap
    tag = uuid.uuid4().hex[:6]
    lead = client_for(f"lead-{tag}@unicommerce.com")
    _into_tech(boss, lead, "team_admin")
    assert lead.put(f"/api/tools/oncall/caps/{_uid(c)}", json={"monthlyCap": 20, "reason": "incident week"}
                    ).status_code == 200
    assert _tool(c, "oncall")["budget"]["userCap"] == 20
    assert c.post(f"/api/conversations/{cid}/messages", json={"text": "again"}).status_code == 200
    wait_run(c, cid)
    assert lead.put(f"/api/tools/oncall/caps/{_uid(c)}", json={"monthlyCap": None}).json()["monthlyCap"] is None
    with SessionLocal() as db:
        for run in db.query(Run).filter_by(conversation_id=cid):
            run.cost_usd = 0                              # leave the tool's total for other tests
        db.commit()


def test_the_tool_cap_stops_everyone(client_for, monkeypatch):
    from platform_api.services import spend
    boss = client_for("boss@unicommerce.com")
    monkeypatch.setattr(spend, "spent", lambda db, tool_id, user_id=None, exclude_run=None: 0.0 if user_id else 40.0)
    r = boss.post("/api/conversations", json={"skillId": "oncall", "text": "hi"})
    assert r.status_code == 409 and "used its $40" in r.json()["detail"]


def test_asking_for_more(client_for):
    boss = client_for("boss@unicommerce.com")
    tag = uuid.uuid4().hex[:6]
    c, lead, other = (client_for(f"{n}-{tag}@unicommerce.com") for n in ("asker", "lead", "other"))
    _into_tech(boss, c)
    _into_tech(boss, lead, "team_admin")
    assert c.post("/api/skills/oncall/cap-requests", json={"amount": 3}).status_code == 400        # not more
    assert other.post("/api/skills/oncall/cap-requests", json={"amount": 10}).status_code == 403   # no access
    req = c.post("/api/skills/oncall/cap-requests", json={"amount": 10, "reason": "release week"}).json()
    again = c.post("/api/skills/oncall/cap-requests", json={"amount": 12, "reason": "release week"}).json()
    assert again["id"] == req["id"] and again["amount"] == 12                 # one pending request, updated
    assert c.get("/api/tools/oncall/cap-requests").status_code == 403
    pending = lead.get("/api/tools/oncall/cap-requests").json()
    mine = next(p for p in pending if p["id"] == req["id"])
    assert mine["current"] == 5 and mine["user"]["email"] == f"asker-{tag}@unicommerce.com"
    out = lead.post(f"/api/tools/oncall/cap-requests/{req['id']}", json={"grant": True, "amount": 8}).json()
    assert out["status"] == "granted"
    assert _tool(c, "oncall")["budget"]["userCap"] == 8
    assert lead.post(f"/api/tools/oncall/cap-requests/{req['id']}", json={"grant": True}).status_code == 404
    audit = {a["action"] for a in boss.get("/api/admin/audit").json()}
    assert "cap_request_decided" in audit and "spend_cap_set" in audit
