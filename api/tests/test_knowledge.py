import io
import json
import zipfile
from types import SimpleNamespace

import pytest


@pytest.fixture
def kbdb(app, tmp_path):
    from fastapi.testclient import TestClient

    from platform_api.db import Conversation, RunEvent, SessionLocal, User
    with TestClient(app):
        pass                                            # run lifespan: db + fts index
    db = SessionLocal()
    from tests.conftest import new_user
    user = db.query(User).filter_by(email="kb@unicommerce.com").first() or new_user(db, "kb@unicommerce.com", "KB")
    conv = Conversation(user_id=user.id, skill_id="sonic", title="kb test")
    db.add(conv)
    db.flush()
    db.add(RunEvent(run_id="r1", conversation_id=conv.id, kind="step",
                    payload={"text": "Read CR-5840", "refs": ["CR-5840"]}))
    db.add(RunEvent(run_id="r1", conversation_id=conv.id, kind="step",
                    payload={"text": "Read Kapture ticket notes", "refs": ["UC958633"]}))
    db.commit()
    repo = tmp_path / "uniware"
    (repo / "UniwareServices").mkdir(parents=True)
    (repo / "UniwareServices" / "GatepassServiceImpl.java").write_text(
        "class GatepassServiceImpl {\n" + "\n" * 50 + "  void shortClose(Gatepass g) {\n    pending -= qty;\n  }\n}\n")
    from platform_api.knowledge import RunCtx
    ctx = RunCtx(run_id="r1", user_id=user.id, conversation_id=conv.id, skill_id="sonic",
                 repos={"uniware": SimpleNamespace(path=str(repo))}, catalog={"Cloud19", "ECloud4"})
    yield db, ctx, repo
    db.close()


def test_code_fact_saved_then_updated(kbdb):
    from platform_api import knowledge as kb
    from platform_api.db import KbFact
    db, ctx, _ = kbdb
    r = kb.propose(db, ctx, note_type="code_component", note_title="GatepassServiceImpl",
                   fact="shortClose lowers pending stock transfer with no floor at zero.",
                   source="uniware:UniwareServices/GatepassServiceImpl.java:52", anchor="shortClose")
    assert r["status"] == "saved"
    r2 = kb.propose(db, ctx, note_type="code_component", note_title="GatepassServiceImpl",
                    fact="shortClose lowers pending_stock_transfer in Java; DB triggers floor it at 0.",
                    source="uniware:UniwareServices/GatepassServiceImpl.java:53", anchor="shortClose")
    assert r2["status"] == "updated"
    statuses = sorted(f.status for f in db.query(KbFact).filter(KbFact.anchor == "shortClose"))
    assert statuses == ["active", "superseded"]


@pytest.mark.parametrize("kwargs,needle", [
    ({"source": "uniware:UniwareServices/Nope.java:1", "anchor": "x12"}, "does not exist"),
    ({"source": "uniware:UniwareServices/GatepassServiceImpl.java:52", "anchor": ""}, "anchor is required"),
    ({"source": "uniware:UniwareServices/GatepassServiceImpl.java:52", "anchor": "notThere"}, "not within 40 lines"),
    ({"source": "uniware:../etc/passwd:1", "anchor": "root"}, "relative to the repo root"),
    ({"source": "other:UniwareServices/GatepassServiceImpl.java:52", "anchor": "shortClose"}, "unknown repo"),
])
def test_code_fact_rejections(kbdb, kwargs, needle):
    from platform_api import knowledge as kb
    db, ctx, _ = kbdb
    with pytest.raises(kb.KbReject, match=needle):
        kb.propose(db, ctx, note_type="code_component", note_title="GatepassServiceImpl",
                   fact="A fact long enough to pass the length check.", **kwargs)


def test_business_fact_needs_ticket_read_in_chat(kbdb):
    from platform_api import knowledge as kb
    db, ctx, _ = kbdb
    ok = kb.propose(db, ctx, note_type="ticket", note_title="CR-5840",
                    fact="Client withdrew the request after going live on batching.", source="CR-5840#comment-97699")
    assert ok["status"] == "saved"
    with pytest.raises(kb.KbReject, match="not read in this chat"):
        kb.propose(db, ctx, note_type="ticket", note_title="CR-9999", fact="Something the chat never saw on a ticket.",
                   source="CR-9999")
    with pytest.raises(kb.KbReject, match="must cite a Jira key"):
        kb.propose(db, ctx, note_type="lesson", note_title="x", fact="An opinion with no source at all here.")


@pytest.mark.parametrize("fact,what", [
    ("Client pays 25000 MRR plus incremental.", "money"),
    ("Contact ankita.chhabra@unicommerce.com for sign-off.", "email"),
    ("Warehouse manager phone is 9876543210.", "phone"),
    ("The api key for the courier is abc.", "credential"),
])
def test_sensitive_facts_rejected(kbdb, fact, what):
    from platform_api import knowledge as kb
    db, ctx, _ = kbdb
    with pytest.raises(kb.KbReject, match=what):
        kb.propose(db, ctx, note_type="ticket", note_title="CR-5840", fact=fact, source="CR-5840")


def test_tenant_only_server_mapping(kbdb):
    from platform_api import knowledge as kb
    db, ctx, _ = kbdb
    r = kb.propose(db, ctx, note_type="tenant", note_title="fablestreet", tenant="fablestreet", server="ECloud4",
                   source="UC958633")
    assert r["status"] == "saved"
    again = kb.propose(db, ctx, note_type="tenant", note_title="fablestreet", tenant="fablestreet", server="ECloud4",
                       source="UC958633")
    assert again["status"] == "unchanged"
    with pytest.raises(kb.KbReject, match="replica catalog"):
        kb.propose(db, ctx, note_type="tenant", note_title="fablestreet", server="NotAServer", source="UC958633")


def test_search_render_prefetch_and_export(kbdb):
    from platform_api import knowledge as kb
    db, ctx, _ = kbdb
    kb.propose(db, ctx, note_type="code_component", note_title="GatepassServiceImpl",
               fact="shortClose lowers pending stock transfer with no floor at zero.",
               source="uniware:UniwareServices/GatepassServiceImpl.java:52", anchor="shortClose", links=["CR-5840"])
    db.commit()
    hits = kb.search(db, "gatepass shortClose")
    assert hits and hits[0].title == "GatepassServiceImpl"
    text = kb.render(db, hits[0])
    assert "uniware:UniwareServices/GatepassServiceImpl.java:52" in text and "[[CR-5840]]" in text
    known = kb.prefetch(db, "Run on CR-5840 please")
    assert "CR-5840" in known and "GatepassServiceImpl" in known
    vault = zipfile.ZipFile(io.BytesIO(kb.export_vault(db)))
    names = vault.namelist()
    assert "index.md" in names and any(n.endswith("GatepassServiceImpl.md") for n in names)
    md = vault.read(next(n for n in names if n.endswith("GatepassServiceImpl.md"))).decode()
    assert md.startswith("---\ntype: code_component") and "[[CR-5840]]" in md
    assert "<graphml" in kb.export_graphml(db) and json.loads(kb.as_json(db))["nodes"]


def test_recheck_marks_changed_code_stale(kbdb):
    from platform_api import knowledge as kb
    from platform_api.db import KbFact
    db, ctx, repo = kbdb
    kb.propose(db, ctx, note_type="code_component", note_title="GatepassServiceImpl",
               fact="shortClose lowers pending stock transfer with no floor at zero.",
               source="uniware:UniwareServices/GatepassServiceImpl.java:52", anchor="shortClose")
    db.commit()
    (repo / "UniwareServices" / "GatepassServiceImpl.java").write_text("class GatepassServiceImpl {}\n")
    counts = kb.recheck_code_facts(db, ctx.repos)
    assert counts["stale"] >= 1
    assert db.query(KbFact).filter(KbFact.anchor == "shortClose", KbFact.status == "stale").count() >= 1


def test_internal_api_requires_live_run_token(app, kbdb):
    from fastapi.testclient import TestClient

    from platform_api.db import Run
    from platform_api.services.runs import hash_token
    db, ctx, _ = kbdb
    with TestClient(app) as c:
        assert c.post("/internal/kb/search", json={"query": "x"}).status_code == 403
        # A live run: the token is valid only while its run is running, and only its hash is stored.
        run = Run(id="r1" + ctx.conversation_id[:8], conversation_id=ctx.conversation_id, user_id=ctx.user_id,
                  skill_id="sonic", status="running", token_hash=hash_token("tok-test"))
        db.add(run)
        db.commit()
        try:
            r = c.post("/internal/kb/propose", headers={"X-Run-Token": "tok-test"},
                       json={"note_type": "ticket", "note_title": "CR-5840", "fact": "Discarded by the client in December.",
                             "source": "CR-5840"})
            assert r.status_code == 200 and r.json()["status"] in ("saved", "unchanged")
            bad = c.post("/internal/kb/propose", headers={"X-Run-Token": "tok-test"},
                         json={"note_type": "ticket", "note_title": "CR-1", "fact": "Never read in this chat at all.",
                               "source": "CR-1"})
            assert bad.status_code == 422 and "not read" in bad.json()["detail"]
            assert "CR-5840" in c.post("/internal/kb/search", headers={"X-Run-Token": "tok-test"},
                                       json={"query": "CR-5840"}).json()["text"]
            run.status = "done"
            db.commit()
            assert c.post("/internal/kb/search", headers={"X-Run-Token": "tok-test"},
                          json={"query": "x"}).status_code == 403          # finished run: token is dead
        finally:
            run.status = "done"
            db.commit()


def test_admin_kb_endpoints_and_seed(client_for, env):
    root = env / "playbooks" / "sonic" / "SKILL.md"
    root.write_text("# sonic\n\n## Lessons log\n\n- 3 Dec 2026, CR-5840: data in the attached sheet resolved it.\n"
                    "- 3 Dec 2026: priority data was stale; always state meta.asof.\n")
    psd = env / "playbooks" / "oncall" / "production-server-debug"
    (psd / "shared").mkdir(parents=True, exist_ok=True)
    (psd / "rca").mkdir(parents=True, exist_ok=True)
    (psd / "shared" / "domain-map.md").write_text(
        "| Module | Entry APIs / triggers | Key services | Key tables | Common failure modes |\n|---|---|---|---|---|\n"
        "| Picking / packing | Picklist APIs | `picklistService` | `picklist`, `picklist_item` | putback pending |\n")
    (psd / "rca" / "2026-09-19-x.md").write_text("# RCA: GRN shows stock, barcodes missing\n\n**Kapture:** UC1083368\n"
                                                 "**Where:** `thesleepcompany` on ECloud9\n\n## 1. What\nText\n## 2. More\n")
    admin = client_for("boss@unicommerce.com")
    member = client_for("member@unicommerce.com")
    assert member.get("/api/admin/kb/graph").status_code == 403
    counts = admin.post("/api/admin/kb/import-seed").json()
    assert counts["facts"] >= 5
    g = admin.get("/api/admin/kb/graph").json()
    titles = {n["title"] for n in g["nodes"]}
    assert {"CR-5840", "Sonic lessons log", "Picking / packing", "picklistService", "thesleepcompany", "ECloud9",
            "UC1083368"} <= titles
    assert g["edges"] and g["stats"]["notes"] == len(g["nodes"])
    nid = next(n["id"] for n in g["nodes"] if n["title"] == "thesleepcompany")
    detail = admin.get(f"/api/admin/kb/notes/{nid}").json()
    assert any(f["text"] == "Server: ECloud9" for f in detail["facts"])
    r = admin.get("/api/admin/kb/export?fmt=obsidian")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert admin.post("/api/admin/kb/import-seed").json()["notes"] == 0      # idempotent


def test_docsites_sidebar_and_markdown():
    from platform_api import docsites
    html_ = ('<button aria-controls="section_1" class="x"><div class="y">Marketplace Integration<svg></svg></div></button>'
             '<ul id="section_1"><li><a href="/docs/mp-overview.html"><span>Basic Overview</span></a></li>'
             '<li><a href="/docs/authentication.html"><span class="m">GET</span><span>Get Authentication</span></a></li></ul>')
    sec = docsites.sidebar_sections(html_)
    assert sec["https://documentation.unicommerce.com/docs/mp-overview.html"] == ("Marketplace Integration", "Basic Overview")
    assert sec["https://documentation.unicommerce.com/docs/authentication.html"][1] == "Get Authentication"
    md = docsites._md('<h2 id="a"><a href="#a" class="anchor"></a>Brief</h2><p>Hello <b>World</b></p><ul><li>one</li></ul>')
    assert "## Brief" in md and "**World**" in md and "* one" in md
    assert docsites._slug_for("https://support.unicommerce.com/index.php/knowledge-base/po-edit/", "support") == "doc/support/po-edit"


def test_admin_search_and_note_export(client_for, kbdb):
    from platform_api import knowledge as kb
    db, _, _ = kbdb
    a = kb.upsert_note(db, "doc", "PO Edit After Approval", summary="Support portal: edit a purchase order",
                       body="Admins can amend quantities on an approved purchase order before GRN.")
    b = kb.upsert_note(db, "topic", "Purchase orders")
    kb.link(db, a, b, "part_of")
    db.flush()
    kb.index_note(db, a)
    kb.index_note(db, b)
    db.commit()
    admin = client_for("boss@unicommerce.com")
    member = client_for("member@unicommerce.com")
    assert member.get("/api/admin/kb/search?q=po").status_code == 403
    assert admin.get("/api/admin/kb/search?q=").json() == []

    hits = admin.get("/api/admin/kb/search?q=purchase").json()
    by_title = {h["title"]: h for h in hits}
    assert hits[0]["title"] == "Purchase orders" and hits[0]["match"] == "title"     # starts-with title first
    assert by_title["PO Edit After Approval"]["match"] == "content"
    assert "\u0002" in by_title["PO Edit After Approval"]["snippet"]                 # highlight markers

    hits = admin.get("/api/admin/kb/search?q=amend quant").json()                     # prefix + AND across words
    assert [h["title"] for h in hits] == ["PO Edit After Approval"]
    assert admin.get('/api/admin/kb/search?q="(*').status_code == 200                 # FTS syntax can't break it

    detail = admin.get(f"/api/admin/kb/notes/{a.id}").json()
    assert detail["links"][0]["slug"] == "topic/Purchase-orders"
    assert member.get(f"/api/admin/kb/notes/{a.id}/export").status_code == 403
    r = admin.get(f"/api/admin/kb/notes/{a.id}/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert "PO%20Edit%20After%20Approval.md" in r.headers["content-disposition"]
    assert r.text.startswith("---\ntype: doc\n") and "# PO Edit After Approval" in r.text and "[[Purchase orders]]" in r.text
    assert admin.get("/api/admin/kb/notes/999999/export").status_code == 404
