"""The uniware-oncall graph for runs. Authorised by the run's own token, and only for tools whose manifest sets
oncall_graph: read to search, readwrite to save. A save is only ever a request the person confirms in the chat."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from platform_api import knowledge as kb
from platform_api import oncall_graph as og
from platform_api.db import Proposal, RunEvent, audit
from platform_api.deps import get_db
from platform_api.routers.internal import run_context
from platform_api.schemas import OncallGetIn, OncallSaveIn, OncallSearchIn

router = APIRouter(prefix="/internal/oncall", include_in_schema=False)


def _level(request: Request, ctx: kb.RunCtx, db: Session) -> str:
    return request.app.state.registry.get(db)[ctx.skill_id].oncall_graph


def reader(request: Request, ctx: kb.RunCtx = Depends(run_context), db: Session = Depends(get_db)) -> kb.RunCtx:
    if _level(request, ctx, db) == "none":
        raise HTTPException(403, "This tool may not use the on-call graph")
    return ctx


def writer(request: Request, ctx: kb.RunCtx = Depends(run_context), db: Session = Depends(get_db)) -> kb.RunCtx:
    if _level(request, ctx, db) != "readwrite":
        raise HTTPException(403, "This tool may not save to the on-call graph")
    return ctx


@router.post("/search")
def search(body: OncallSearchIn, ctx: kb.RunCtx = Depends(reader), db: Session = Depends(get_db)) -> dict:
    hits = og.search(db, **body.model_dump())
    audit(db, "oncall_lookup", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.query[:200],
          outcome=str(len(hits)), run=ctx.run_id)
    db.commit()
    text = "\n\n".join(og.render(d) for d in hits)
    return {"text": text or "No similar past issue found. Try the exact error text, or fewer words.", "issues": hits}


@router.post("/get")
def get(body: OncallGetIn, ctx: kb.RunCtx = Depends(reader), db: Session = Depends(get_db)) -> dict:
    try:
        d = og.get(db, body.issue_id)
    except kb.KbReject as exc:
        raise HTTPException(404, str(exc)) from exc
    audit(db, "oncall_lookup", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.issue_id, outcome="1",
          run=ctx.run_id)
    db.commit()
    return {"text": og.render(d, max_tickets=50), "issue": d}


@router.post("/save")
def save(body: OncallSaveIn, ctx: kb.RunCtx = Depends(writer), db: Session = Depends(get_db)) -> dict:
    fields = body.model_dump()
    try:
        similar = og.check_save(db, ctx, **fields)
    except kb.KbReject as exc:
        audit(db, "oncall_rejected", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.ticket_id,
              outcome="rejected", reason=str(exc)[:300], run=ctx.run_id)
        db.commit()
        raise HTTPException(422, str(exc)) from exc
    if similar:
        return {"status": "candidates", "text": "Not saved yet: similar issues exist. Call again with the issue_id of the "
                "same problem, or with force_new=true if none is.\n\n" + "\n\n".join(og.render(d, 3) for d in similar)}
    # The person has chosen by now: the save itself must not stop at a similar issue again.
    p = Proposal(conversation_id=ctx.conversation_id, run_id=ctx.run_id, user_id=ctx.user_id, kind="oncall_save",
                 target=body.ticket_id, body=json.dumps({**fields, "force_new": not body.issue_id}))
    db.add(p)
    db.flush()
    db.add(RunEvent(run_id=ctx.run_id, conversation_id=ctx.conversation_id, kind="proposal",
                    payload={"id": p.id, "kind": p.kind, "target": p.target, "status": "pending"}))
    audit(db, "oncall_save_proposed", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.ticket_id,
          outcome="pending", proposal=p.id, run=ctx.run_id)
    db.commit()
    return {"status": "pending", "text": "Waiting for the user to confirm with the Save card in the chat; it is not saved "
                                         "yet. Do not ask again."}
