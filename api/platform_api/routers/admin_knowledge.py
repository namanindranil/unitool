"""Admin: the knowledge base (graph, notes, search, edits, imports, exports)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platform_api import knowledge as kb
from platform_api.config import Settings
from platform_api.db import Audit, KbFact, KbNote, SessionLocal, User, audit, now
from platform_api.deps import allowed, get_db, repos, settings
from platform_api.policy import Action
from platform_api.repos import Repo, refresh
from platform_api.schemas import KbFactPatch, KbNotePatch
from platform_api.tools import load_tools

router = APIRouter(prefix="/api/admin/kb", tags=["knowledge"])
admin_only = allowed(Action.ADMIN_KNOWLEDGE)
log = logging.getLogger("platform.kb")


def _note(db: Session, nid: int) -> KbNote:
    note = db.get(KbNote, nid)
    if note is None:
        raise HTTPException(404, "Note not found")
    return note


@router.post("/import-sites")
def import_sites(admin: User = Depends(admin_only), db: Session = Depends(get_db)) -> dict:
    from platform_api import docsites
    if docsites.PROGRESS.state == "running":
        return docsites.PROGRESS.as_dict()
    audit(db, "kb_sites_import", user_id=admin.id, outcome="started")
    db.commit()
    threading.Thread(target=docsites.run_import, args=(SessionLocal,), name="docsites-import", daemon=True).start()
    time.sleep(0.2)                  # let the import report "running" before answering
    return docsites.PROGRESS.as_dict()


@router.get("/import-sites")
def import_sites_status(_: User = Depends(admin_only)) -> dict:
    from platform_api import docsites
    return docsites.PROGRESS.as_dict()


@router.get("/graph")
def graph(_: User = Depends(admin_only), db: Session = Depends(get_db)) -> dict:
    g = kb.graph(db)
    week = now() - timedelta(days=7)
    acts: dict[str, int] = {a: n for a, n in db.execute(
        select(Audit.action, func.count()).where(Audit.at >= week,
                                                 Audit.action.in_(["kb_lookup", "kb_saved", "kb_rejected"]))
        .group_by(Audit.action)).all()}
    g["stats"] = {"notes": len(g["nodes"]), "links": len(g["edges"]), "facts": sum(n["facts"] for n in g["nodes"]),
                  "stale": sum(n["stale"] for n in g["nodes"]), "lookups7d": acts.get("kb_lookup", 0),
                  "saved7d": acts.get("kb_saved", 0), "rejected7d": acts.get("kb_rejected", 0)}
    return g


@router.get("/notes/{nid}")
def note(nid: int, _: User = Depends(admin_only), db: Session = Depends(get_db)) -> dict:
    return kb.note_detail(db, _note(db, nid))


@router.get("/search")
def search(q: str = "", limit: int = 20, _: User = Depends(admin_only), db: Session = Depends(get_db)) -> list[dict]:
    return kb.admin_search(db, q[:200], max(1, min(limit, 50)))


@router.get("/notes/{nid}/export")
def export_note(nid: int, admin: User = Depends(admin_only), db: Session = Depends(get_db)) -> Response:
    n = _note(db, nid)
    name = kb._md_name(n)
    audit(db, "kb_note_export", user_id=admin.id, target=n.slug, outcome="ok")
    db.commit()
    return Response(kb.note_markdown(db, n), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"note.md\"; filename*=UTF-8''{quote(name)}"})


@router.patch("/notes/{nid}")
def change_note(nid: int, body: KbNotePatch, admin: User = Depends(admin_only), db: Session = Depends(get_db)) -> dict:
    n = _note(db, nid)
    if body.summary is not None:
        n.summary = body.summary.strip()
    if body.archived is not None:
        n.archived = body.archived
    n.updated_at = now()
    kb.index_note(db, n)
    audit(db, "kb_note_changed", user_id=admin.id, target=n.slug, outcome="ok",
          archived=body.archived, summary_changed=body.summary is not None)
    db.commit()
    return kb.note_detail(db, n)


@router.patch("/facts/{fid}")
def change_fact(fid: int, body: KbFactPatch, admin: User = Depends(admin_only), db: Session = Depends(get_db)) -> dict:
    f = db.get(KbFact, fid)
    if f is None:
        raise HTTPException(404, "Fact not found")
    f.status = body.status
    n = _note(db, f.note_id)
    kb.index_note(db, n)
    audit(db, "kb_fact_changed", user_id=admin.id, target=n.slug, outcome=body.status, fact=fid)
    db.commit()
    return kb.note_detail(db, n)


@router.post("/recheck")
def recheck(admin: User = Depends(admin_only), db: Session = Depends(get_db),
            all_repos: dict[str, Repo] = Depends(repos)) -> dict:
    for name, repo in all_repos.items():
        try:
            refresh(repo)
        except Exception:  # noqa: BLE001 - recheck against whatever copy we have
            log.warning("repo refresh failed for %s; rechecking the existing copy", name, exc_info=True)
    counts = kb.recheck_code_facts(db, all_repos)
    audit(db, "kb_recheck", user_id=admin.id, outcome="ok", **counts)
    db.commit()
    return counts


@router.post("/import-seed")
def import_seed(admin: User = Depends(admin_only), db: Session = Depends(get_db),
                s: Settings = Depends(settings)) -> dict:
    """Seed notes come from the playbooks in the repository (the lessons log, RCA docs and domain map), the
    latest copy, not from a tool's published version."""
    repo_tools = load_tools(s)
    sonic = repo_tools["sonic"].entry if "sonic" in repo_tools else None
    oncall = repo_tools["oncall"].skill_dir if "oncall" in repo_tools else None
    counts = kb.import_seed(db, sonic, oncall)
    audit(db, "kb_seed_import", user_id=admin.id, outcome="ok", **counts)
    db.commit()
    return counts


@router.get("/export")
def export(fmt: str = "obsidian", _: User = Depends(admin_only), db: Session = Depends(get_db)) -> Response:
    stamp = now().strftime("%Y%m%d")
    if fmt == "obsidian":
        return Response(kb.export_vault(db), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="unitool-knowledge-{stamp}.zip"'})
    if fmt == "graphml":
        return Response(kb.export_graphml(db), media_type="application/xml",
                        headers={"Content-Disposition": f'attachment; filename="unitool-knowledge-{stamp}.graphml"'})
    if fmt == "json":
        return Response(kb.as_json(db), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="unitool-knowledge-{stamp}.json"'})
    raise HTTPException(400, "fmt must be obsidian, graphml or json")
