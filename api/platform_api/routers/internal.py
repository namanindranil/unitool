"""Knowledge-base calls from running skills. Authorised by the per-run token alone: random, stored only as a hash,
valid only while its run is running, and never sent to a browser."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from platform_api import knowledge as kb
from platform_api.db import audit
from platform_api.deps import get_db
from platform_api.runner import catalog_server_names
from platform_api.schemas import KbGetIn, KbProposeIn, KbSearchIn
from platform_api.services import runs

router = APIRouter(prefix="/internal/kb", include_in_schema=False)


def run_context(request: Request, db: Session = Depends(get_db)) -> kb.RunCtx:
    run = runs.live_run_by_token(db, request.headers.get("X-Run-Token", ""))
    tool = request.app.state.registry.get(db).get(run.skill_id) if run else None
    if run is None or tool is None:
        raise HTTPException(403, "Not a live skill run")
    all_repos = request.app.state.repos
    return kb.RunCtx(run_id=run.id, user_id=run.user_id, conversation_id=run.conversation_id, skill_id=run.skill_id,
                     repos={n: all_repos[n] for n in tool.repos if n in all_repos}, catalog=set(catalog_server_names()))


@router.post("/search")
def search(body: KbSearchIn, ctx: kb.RunCtx = Depends(run_context), db: Session = Depends(get_db)) -> dict:
    notes = kb.search(db, body.query, max(1, min(body.limit, 8)))
    audit(db, "kb_lookup", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.query[:200], outcome=str(len(notes)),
          run=ctx.run_id)
    db.commit()
    if not notes:
        return {"text": "No notes match. Explore as usual, and save what you verify with kb_propose."}
    return {"text": "\n\n".join(kb.render(db, n, max_facts=6, body_chars=400) for n in notes)}


@router.post("/get")
def get(body: KbGetIn, ctx: kb.RunCtx = Depends(run_context), db: Session = Depends(get_db)) -> dict:
    note = kb.get_note(db, body.title)
    audit(db, "kb_lookup", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.title[:200],
          outcome="1" if note else "0", run=ctx.run_id)
    db.commit()
    chars = 14000 if note is not None and note.type == "doc" else 3000
    return {"text": kb.render(db, note, max_facts=20, body_chars=chars) if note else f"No note titled {body.title!r}."}


@router.post("/propose")
def propose(body: KbProposeIn, ctx: kb.RunCtx = Depends(run_context), db: Session = Depends(get_db)) -> dict:
    if kb.stated_by_user(body.source):
        return _ask_to_confirm(db, ctx, body)
    try:
        res = kb.propose(db, ctx, **body.model_dump())
    except kb.KbReject as exc:
        db.rollback()
        audit(db, "kb_rejected", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.note_title[:200],
              outcome="rejected", reason=str(exc)[:300], source=body.source[:200], run=ctx.run_id)
        db.commit()
        raise HTTPException(422, str(exc)) from exc
    audit(db, "kb_saved", user_id=ctx.user_id, skill_id=ctx.skill_id, target=res["note"], outcome=res["status"],
          source=body.source[:200], run=ctx.run_id)
    db.commit()
    return {"text": res["message"], **res}


def _ask_to_confirm(db: Session, ctx: kb.RunCtx, body: KbProposeIn) -> dict:
    """A fact only the user stated in this chat: shown to them as a Save card; saved only if they confirm."""
    from platform_api.db import Proposal, RunEvent
    fact = body.model_dump()
    title = body.note_title.strip()
    if not title:
        raise HTTPException(422, "note_title is required")
    p = Proposal(conversation_id=ctx.conversation_id, run_id=ctx.run_id, user_id=ctx.user_id, kind="kb_fact",
                 target=title[:40], body=json.dumps(fact))
    db.add(p)
    db.flush()
    db.add(RunEvent(run_id=ctx.run_id, conversation_id=ctx.conversation_id, kind="proposal",
                    payload={"id": p.id, "kind": "kb_fact", "target": p.target, "status": "pending"}))
    audit(db, "kb_fact_proposed", user_id=ctx.user_id, skill_id=ctx.skill_id, target=title[:200], outcome="pending",
          proposal=p.id, run=ctx.run_id)
    db.commit()
    return {"text": "Waiting for the user to confirm this fact with the Save card in the chat; it is not saved yet. "
                    "Do not propose it again.", "status": "pending"}
