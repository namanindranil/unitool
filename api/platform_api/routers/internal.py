"""Knowledge-base calls from running skills. Authorised by the per-run token alone: random, valid only while its run
is live, and never sent to a browser."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from platform_api import knowledge as kb
from platform_api.db import audit
from platform_api.deps import get_db
from platform_api.schemas import KbGetIn, KbProposeIn, KbSearchIn
from platform_api.worker import RUN_TOKENS

router = APIRouter(prefix="/internal/kb", include_in_schema=False)


def run_context(request: Request) -> kb.RunCtx:
    ctx = RUN_TOKENS.get(request.headers.get("X-Run-Token", ""))
    if ctx is None:
        raise HTTPException(403, "Not a live skill run")
    return ctx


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
