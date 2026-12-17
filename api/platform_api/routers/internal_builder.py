"""The tool builder's draft tools. Authorised by the run's own token: the run must be a live builder chat, and the
person chatting must still manage the tool being built. Every change goes through the same checks as the editor."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from platform_api.db import Conversation, User
from platform_api.deps import get_db
from platform_api.schemas import DraftIn, FileIn
from platform_api.services import runs, tool_builder

router = APIRouter(prefix="/internal/builder", include_in_schema=False)


@dataclass(frozen=True)
class BuildCtx:
    user: User
    tool_id: str


def build_context(request: Request, db: Session = Depends(get_db)) -> BuildCtx:
    run = runs.live_run_by_token(db, request.headers.get("X-Run-Token", ""))
    conv = db.get(Conversation, run.conversation_id) if run else None
    user = db.get(User, run.user_id) if run else None
    if run is None or conv is None or user is None or conv.mode != "build" or not conv.target_tool_id:
        raise HTTPException(403, "Not a live tool-builder run")
    return BuildCtx(user=user, tool_id=conv.target_tool_id)


def summary(out: dict) -> dict:
    """The draft as the builder reads it: settings, files with their text, approved connectors, what is left."""
    d = out.get("draft") or {}
    lines = [f"Tool id: {out['id']} (owned by {out['ownerTeam']}; "
             f"{'published as version ' + str(out['currentVersion']) if out['currentVersion'] else 'never published'})",
             f"Draft version {d.get('version')}: name {d.get('name')!r}, description {d.get('description')!r}",
             f"Starter prompts: {d.get('starterPrompts')}", f"Knowledge: {d.get('knowledge')}, effort: {d.get('effort')}",
             f"Connectors in the draft: {d.get('connectors') or 'none'}",
             "Connectors approved for the team: " + ("; ".join(f"{c['id']} (tools: {', '.join(c['tools'])})"
                                                                 for c in out["availableConnectors"]) or "none"),
             "Still stops publishing: " + (" | ".join(d.get("problems") or []) or "nothing"), "", "Files:"]
    for f in d.get("files", []):
        text = f["content"] if len(f["content"]) <= 12000 else f["content"][:12000] + "\n[... cut: file continues]"
        lines += [f"--- {f['path']} ({f['size']} bytes) ---", text]
    return {"text": "\n".join(lines)}


def _do(fn, *args):
    try:
        return summary(fn(*args))
    except HTTPException as exc:
        return {"text": f"Not changed: {exc.detail}"}


@router.post("/get")
def get(ctx: BuildCtx = Depends(build_context), db: Session = Depends(get_db)) -> dict:
    return _do(tool_builder.get, db, ctx.user, ctx.tool_id)


@router.post("/write")
def write(body: FileIn, ctx: BuildCtx = Depends(build_context), db: Session = Depends(get_db)) -> dict:
    res = _do(tool_builder.write_file, db, ctx.user, ctx.tool_id, body.path, body.content)
    return res if res["text"].startswith("Not changed") else {"text": f"Saved {body.path}."}


@router.post("/delete")
def delete(body: dict, ctx: BuildCtx = Depends(build_context), db: Session = Depends(get_db)) -> dict:
    res = _do(tool_builder.delete_file, db, ctx.user, ctx.tool_id, str(body.get("path", "")))
    return res if res["text"].startswith("Not changed") else {"text": f"Deleted {body.get('path')}."}


@router.post("/update")
def update(body: DraftIn, ctx: BuildCtx = Depends(build_context), db: Session = Depends(get_db)) -> dict:
    res = _do(tool_builder.update, db, ctx.user, ctx.tool_id, body.model_dump(exclude_unset=True))
    return res if res["text"].startswith("Not changed") else {"text": "Settings saved."}
