"""The uniware-oncall graph: past tickets as module > sub-module > issue > solution, kept apart from the main graph."""
import itertools
import json
import uuid
from datetime import datetime
from pathlib import Path

import pytest

from tests.test_code_changes import _end, _live_run
from tests.test_knowledge import kbdb  # noqa: F401 - fixture

KEYS = itertools.count(1)           # not random: ten random digits in a row read as a phone number, which is refused


def _ticket() -> str:
    return "UC" + str(uuid.uuid4().int)[:8]


def _issue(word: str, *, key: str = "", solved: bool = True, tenant: str = "examplebrand", module: str = "Outbound",
           sub_module: str = "Picklist", title: str = "") -> dict:
    ev = [{"ticket": _ticket(), "tenant": tenant, "date": "2026-08-14"}]
    return {"key": key or f"k-{next(KEYS)}", "module": module, "sub_module": sub_module,
            "title": title or f"Picklist {word} stays open", "symptoms": f"The {word} picklist cannot be closed.",
            "errors": [f"{word}Exception"], "keywords": ["picklist", word],
            "solutions": [{"key": "s1", "cause": "The putback was pending.", "steps": "Complete the putback, then close it.",
                           "confirmed": "yes", "who": "support", "evidence": ev}] if solved else [],
            "references": [] if solved else [{**ev[0], "kind": "no_fix", "cause": ""}]}


def _load(db, *issues):
    from platform_api import oncall_graph as og
    return og.import_issues(db, [json.dumps(i) for i in issues])


@pytest.fixture
def word():
    return "zq" + uuid.uuid4().hex[:8]


def test_import_builds_the_tree_and_running_it_again_changes_nothing(kbdb, word):  # noqa: F811
    from platform_api import knowledge as kb
    from platform_api.db import KbFact, KbNote
    db, _, _ = kbdb
    issue = _issue(word)
    assert _load(db, issue)["created"] == 1
    note = db.query(KbNote).filter_by(slug=f"oncall/issue/{issue['key']}").one()
    kinds = {n.type: n for n in kb.neighbours(db, note)}
    assert set(kinds) == {"oncall_submodule", "oncall_solution"}
    module = next(n for n in kb.neighbours(db, kinds["oncall_submodule"]) if n.type == "oncall_module")
    assert module.title == "Outbound"
    assert "uniware-oncall" in [n.title for n in kb.neighbours(db, module)]
    before = (db.query(KbNote).count(), db.query(KbFact).count())
    res = _load(db, issue)
    assert res["created"] == 0 and res["updated"] == 1
    assert (db.query(KbNote).count(), db.query(KbFact).count()) == before


def test_import_holds_back_bad_issues_and_loads_the_rest(kbdb, word):  # noqa: F811
    db, _, _ = kbdb
    mail, place = _issue(word), _issue(word, module="Made up")
    mail["solutions"][0]["steps"] = "Write to someone@example.com"
    res = _load(db, mail, place, _issue(word))
    assert res["created"] == 1
    assert {h["key"]: h["reason"] for h in res["held_back"]}.keys() == {mail["key"], place["key"]}
    assert "email" in res["held_back"][0]["reason"] and "module" in res["held_back"][1]["reason"]


@pytest.mark.parametrize("text,ok", [
    ("The password reset email does not arrive", True), ("Regenerate the API key in channel settings", True),
    ("Recharge fails with payment pending", True),
    ("password: Abcd@1234", False), ("token=not-a-real-one", False), ("password is Abc12345", False),
    ("refresh_token: not-a-real-one", False), ('"soapPassword": "not-a-real-one"', False),
    ("tenantAccessSecret=not-a-real-one", False), ("<soapPassword>not-a-real-one</soapPassword>", False),
    ("The refresh_token has expired, so reconnect the channel", True), ("Enter the soapPassword again", True),
    ("Set tokenExpiry: 3600", True), ('The response had "nextToken": null', True),
    ("password: nullable-1", False),
    ("call 9876543210", False), ("refund of Rs. 5,000", False), ("write to a@b.co", False)])
def test_personal_data_check_allows_talking_about_passwords_but_not_one(text, ok):
    from platform_api import oncall_graph as og
    from platform_api.knowledge import KbReject
    if ok:
        og.check_text(text)
    else:
        with pytest.raises(KbReject):
            og.check_text(text)


def test_search_ranks_solved_issues_above_unsolved_ones(kbdb, word):  # noqa: F811
    from platform_api import oncall_graph as og
    db, _, _ = kbdb
    # loaded first and otherwise the same, so only the missing fix can put it second
    _load(db, _issue(word, solved=False), _issue(word), _issue("unrelated"))
    hits = og.search(db, f"{word} picklist")
    assert word not in hits[2]["title"]                   # but still above a solved issue that barely matches
    hits = hits[:2]
    assert [bool(h["solutions"]) for h in hits] == [True, False]
    assert hits[1]["references"][0]["kind"] == "no_fix"
    assert hits[0]["id"].startswith("OCI-") and hits[0]["solutions"][0]["id"].startswith("OCS-")
    ev = hits[0]["solutions"][0]["evidence"][0]
    assert ev["tenant"] == "examplebrand" and ev["date"] == "2026-08-14" and ev["ticket"].startswith("UC")


def test_search_puts_the_issue_with_more_tickets_first(kbdb, word):  # noqa: F811
    from platform_api import oncall_graph as og
    db, _, _ = kbdb
    common, rare = _issue(word), _issue(word)
    ev = common["solutions"][0]["evidence"][0]
    common["solutions"][0]["evidence"] = [{**ev, "ticket": f"UC{500000 + i}"} for i in range(40)]
    exact = _issue(f"{word} wave label")
    _load(db, rare, common, exact)
    counts = [len(h["solutions"][0]["evidence"]) for h in og.search(db, f"{word} picklist")][:2]
    assert counts[0] == 40
    assert "wave label" in og.search(db, f"{word} wave label")[0]["title"]     # a closer match still wins


def test_search_marks_the_same_tenant_first_without_hiding_others(kbdb, word):  # noqa: F811
    from platform_api import oncall_graph as og
    db, _, _ = kbdb
    _load(db, _issue(word, tenant="brandone"), _issue(word, tenant="brandtwo"))
    hits = og.search(db, word, tenant="brandtwo")
    assert [h["sameTenant"] for h in hits] == [True, False]


def test_search_filters_by_module_and_finds_text_in_solutions(kbdb, word):  # noqa: F811
    from platform_api import oncall_graph as og
    db, _, _ = kbdb
    issue = _issue("plain")
    issue["solutions"][0]["steps"] = f"Turn on the {word} setting."
    _load(db, issue)
    assert len(og.search(db, f"where is the {word} setting")) == 1
    assert og.search(db, word, module="Returns") == []
    assert len(og.search(db, word, module="outbound", sub_module="picklist")) == 1


def test_the_main_graph_never_shows_or_links_on_call_notes(kbdb, word):  # noqa: F811
    from platform_api import knowledge as kb
    from platform_api.db import KbNote
    db, ctx, _ = kbdb
    issue = _issue(word)
    _load(db, issue)
    ticket = issue["solutions"][0]["evidence"][0]["ticket"]
    assert kb.search(db, word) == []
    assert kb.get_note(db, issue["title"]) is None and kb.get_note(db, f"oncall/issue/{issue['key']}") is None
    assert kb.prefetch(db, f"Look at {ticket}") == ""
    kb.propose(db, ctx, note_type="flow", note_title=f"Flow {word[:6]}x", fact="Gatepass closes after the last scan.",
               source="UC958633", links=[issue["title"]])
    note = db.query(KbNote).filter_by(slug=f"oncall/issue/{issue['key']}").one()
    assert all(n.type.startswith("oncall_") for n in kb.neighbours(db, note))


def test_main_search_still_finds_articles_when_on_call_notes_match_better(kbdb, word):  # noqa: F811
    from platform_api import knowledge as kb
    db, _, _ = kbdb
    doc = kb.upsert_note(db, "doc", f"Guide {uuid.uuid4().hex[:6]}", body=f"{word} " + "filler " * 300)
    kb.index_note(db, doc)
    _load(db, *[_issue(word) for _ in range(20)])
    assert [n.id for n in kb.search(db, word, limit=5)] == [doc.id]


def test_reindexing_keeps_on_call_search_working(kbdb, word):  # noqa: F811
    from platform_api import knowledge as kb
    from platform_api import oncall_graph as og
    db, _, _ = kbdb
    issue = _issue("plain")
    issue["solutions"][0]["steps"] = f"Turn on {word}."
    _load(db, issue)
    kb.reindex_all(db)
    assert len(og.search(db, word)) == 1


@pytest.fixture
def oncall_tool(monkeypatch):
    """The sonic tool, given access to the on-call graph for one test."""
    from dataclasses import replace

    from platform_api.services.tool_registry import ToolRegistry
    real = ToolRegistry.get

    def give(level):
        monkeypatch.setattr(ToolRegistry, "get", lambda self, db: {
            k: replace(t, oncall_graph=level) if k == "sonic" else t for k, t in real(self, db).items()})
    return give


def _chat(client_for):
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"oc-{uuid.uuid4().hex[:6]}@unicommerce.com")
    tech = next(t for t in boss.get("/api/admin/teams").json() if t["name"] == "Tech")
    boss.patch(f"/api/admin/users/{c.get('/api/me').json()['id']}", json={"teamId": tech["id"]})
    return c, *_live_run(c, "sonic")


def _read(cid, run_id, *tickets):
    from platform_api.db import RunEvent, SessionLocal
    with SessionLocal() as db:
        db.add(RunEvent(run_id=run_id, conversation_id=cid, kind="step", payload={"text": "Read", "refs": list(tickets)}))
        db.commit()


def test_access_follows_the_tools_setting(client_for, oncall_tool, word):
    from fastapi.testclient import TestClient

    from platform_api.main import app
    c, cid, run_id, h = _chat(client_for)
    save = {"ticket_id": "UC111111", "module": "Outbound", "sub_module": "Picklist", "issue": word, "steps": "x" * 20}
    try:
        with TestClient(app) as api:
            assert api.post("/internal/oncall/search", headers=h, json={"query": word}).status_code == 403
            oncall_tool("read")
            assert api.post("/internal/oncall/search", headers=h, json={"query": word}).status_code == 200
            assert api.post("/internal/oncall/save", headers=h, json=save).status_code == 403
            assert api.post("/internal/oncall/search", json={"query": word}).status_code == 403
    finally:
        _end(run_id)


def test_a_save_waits_for_the_person_then_lands_on_the_issue(client_for, oncall_tool, kbdb, word):  # noqa: F811
    from fastapi.testclient import TestClient

    from platform_api import oncall_graph as og
    from platform_api.db import SessionLocal
    from platform_api.main import app
    db, _, _ = kbdb
    _load(db, _issue(word))
    known = og.search(db, word)[0]
    oncall_tool("readwrite")
    c, cid, run_id, h = _chat(client_for)
    ticket = _ticket()
    body = {"ticket_id": ticket, "module": "Outbound", "sub_module": "Picklist", "issue": f"Picklist {word} stays open",
            "cause": "A stale lock", "steps": "Restart the picklist job, then close it.", "tenant": "brandnew",
            "ticket_status": "Complete"}
    try:
        with TestClient(app) as api:
            r = api.post("/internal/oncall/save", headers=h, json=body)
            assert r.status_code == 422 and "not read in this chat" in r.json()["detail"]
            _read(cid, run_id, ticket)
            r = api.post("/internal/oncall/save", headers=h, json={**body, "sub_module": "Invented"})
            assert r.status_code == 422 and "sub-module" in r.json()["detail"]
            r = api.post("/internal/oncall/save", headers=h, json={**body, "steps": "mail a@b.co and wait"})
            assert r.status_code == 422 and "email" in r.json()["detail"]
            r = api.post("/internal/oncall/save", headers=h, json=body).json()
            assert r["status"] == "candidates" and known["id"] in r["text"]          # a close match: choose, don't duplicate
            r = api.post("/internal/oncall/save", headers=h, json={**body, "issue_id": known["id"]}).json()
            assert r["status"] == "pending"
    finally:
        _end(run_id)
    with SessionLocal() as fresh:
        assert len(og.get(fresh, known["id"])["solutions"]) == 1                     # nothing saved yet
    card = next(p for p in c.get(f"/api/conversations/{cid}").json()["proposals"] if p["kind"] == "oncall_save")
    assert c.post(f"/api/proposals/{card['id']}/approve", json={}).json()["status"] == "posted"
    with SessionLocal() as fresh:
        got = og.get(fresh, known["id"])
        assert len(got["solutions"]) == 2
        assert got["solutions"][1]["evidence"][0]["ticket"] == ticket


def test_open_tickets_are_left_out_of_search_until_complete(kbdb, word):  # noqa: F811
    from platform_api import oncall_graph as og
    db, ctx, _ = kbdb
    args = dict(ticket_id="UC958633", module="Outbound", sub_module="Picklist", issue=f"New {word} problem",
                steps="Restart the picklist job.", tenant="brandnew", force_new=True)
    og.save(db, ctx, **args, ticket_status="Pending")
    hit = og.search(db, word)[0]
    assert hit["solutions"] == []
    assert og.search(db, word, include_unconfirmed=True)[0]["solutions"][0]["evidence"][0]["confirmed"] is False
    og.save(db, ctx, **{**args, "force_new": False}, issue_id=hit["id"], solution_id=og.get(db, hit["id"])["solutions"][0]["id"],
            ticket_status="Complete")
    assert og.search(db, word)[0]["solutions"][0]["evidence"][0]["confirmed"] is True


def test_manifest_setting_decides_the_tools_a_run_gets(app, env):
    from dataclasses import replace

    from platform_api import runner
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal
    base = app.state.registry.get(SessionLocal())["sonic"]

    def lists(level):
        cmd = runner.command(replace(base, oncall_graph=level), get_settings(), "q", Path("/s"), Path("/m"), [], None)
        return [cmd[cmd.index(f) + 1].split(",") for f in ("--allowedTools", "--disallowedTools")]
    s, g, w = ("mcp__platform__oncall_" + n for n in ("search", "get", "save"))
    assert base.oncall_graph == "none"
    allowed, blocked = lists("none")
    assert not {s, g, w} & set(allowed) and {s, g, w} <= set(blocked)
    allowed, blocked = lists("read")
    assert {s, g} <= set(allowed) and w in blocked
    allowed, blocked = lists("readwrite")
    assert {s, g, w} <= set(allowed)


def test_manifest_setting_survives_import_and_rejects_typos(env, tmp_path):
    from dataclasses import replace

    import yaml

    from platform_api.config import get_settings
    from platform_api.tools import load_tools
    m = yaml.safe_load((env / "tools" / "qna.yaml").read_text())
    s = replace(get_settings(), tools_dir=tmp_path)
    (tmp_path / "qna.yaml").write_text(yaml.safe_dump({**m, "oncall_graph": "readwrite"}))
    assert load_tools(s)["qna"].oncall_graph == "readwrite"
    (tmp_path / "qna.yaml").write_text(yaml.safe_dump({**m, "oncall_graph": "write"}))
    with pytest.raises(ValueError, match="oncall_graph"):
        load_tools(s)


def test_dates_are_the_tickets_not_the_imports(kbdb, word):  # noqa: F811
    from platform_api.db import KbFact
    db, _, _ = kbdb
    issue = _issue(word)
    _load(db, issue)
    f = db.query(KbFact).filter_by(source_ref=issue["solutions"][0]["evidence"][0]["ticket"]).one()
    assert f.verified_at.date() == datetime(2026, 8, 14).date()


def test_a_check_only_load_reports_and_saves_nothing(kbdb, word):  # noqa: F811
    from platform_api import oncall_graph as og
    db, _, _ = kbdb
    res = og.import_issues(db, [json.dumps(_issue(word)), "not json"], check_only=True)
    assert res["created"] == 1 and res["held_back"][0]["key"] == "line 2"
    assert og.search(db, word) == []


def test_a_held_back_issue_leaves_nothing_behind(kbdb, word):  # noqa: F811
    from platform_api.db import KbNote
    db, _, _ = kbdb
    bad = _issue(word)
    bad["solutions"][0]["evidence"][0]["ticket"] = "not-a-ticket"
    assert _load(db, bad)["held_back"][0]["key"] == bad["key"]
    assert db.query(KbNote).filter(KbNote.slug.like(f"oncall/%{bad['key']}%")).count() == 0


def test_the_vault_export_leaves_on_call_notes_out(kbdb, word):  # noqa: F811
    import io
    import zipfile

    from platform_api import knowledge as kb
    db, _, _ = kbdb
    _load(db, _issue(word), _issue(word))                 # same title twice: they would overwrite each other
    names = zipfile.ZipFile(io.BytesIO(kb.export_vault(db))).namelist()
    assert not [n for n in names if n.startswith("oncall_")]
