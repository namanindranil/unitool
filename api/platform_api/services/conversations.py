"""Chats: starting turns, reading a conversation with its runs and events, and the files a run wrote."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import Conversation, Message, Proposal, Run, RunEvent, User, audit, now
from platform_api.policy import Action, require
from platform_api.presenters import iso, proposal_out
from platform_api.runner import title_from
from platform_api.services import claude_access, spend
from platform_api.services import runs as run_queue
from platform_api.services.runs import RunQueue
from platform_api.tools import Tool

FILE_NAME = re.compile(r"[A-Za-z0-9._ ()+-]+")
EVENT_KINDS_IN_HISTORY = ["step", "blocked", "file", "notice", "error"]


def get_own(db: Session, user: User, cid: str, action: Action = Action.CONVERSATION_READ) -> Conversation:
    conv = db.get(Conversation, cid)
    require(user, action, conv)
    assert conv is not None   # require() raised otherwise
    return conv


def list_for(db: Session, user: User) -> list[dict[str, Any]]:
    rows = db.scalars(select(Conversation).where(Conversation.user_id == user.id, Conversation.archived.is_(False))
                      .order_by(Conversation.updated_at.desc()).limit(100))
    return [{"id": c.id, "skillId": c.skill_id, "title": c.title, "updatedAt": iso(c.updated_at), "mode": c.mode}
            for c in rows]


BUSY = "A reply is still being written in this chat"


def start_turn(db: Session, queue: RunQueue, user: User, conv: Conversation, text: str) -> Run:
    if run_queue.is_busy(db, conv.id):   # same connection as the request: never hold one and wait for another
        raise HTTPException(409, BUSY)
    run = Run(conversation_id=conv.id, user_id=user.id, skill_id=conv.skill_id)
    db.add(run)
    try:
        db.flush()            # the database allows one queued or running turn per chat
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, BUSY) from exc
    db.add(Message(conversation_id=conv.id, role="user", content=text, run_id=run.id))
    db.add(RunEvent(run_id=run.id, conversation_id=conv.id, kind="status", payload={"status": "queued"}))
    conv.updated_at = now()
    audit(db, "run_started", user_id=user.id, skill_id=conv.skill_id, target=conv.title, outcome="queued", run=run.id)
    db.commit()
    if not queue.submit(run.id, conv.id):
        raise HTTPException(409, BUSY)
    return run


def create(db: Session, queue: RunQueue, tools: dict[str, Tool], user: User, tool_id: str, text: str,
           model: str = "") -> tuple[Conversation, Run]:
    if tool_id not in tools or tools[tool_id].kind != "tool":
        raise HTTPException(404, "Unknown tool")
    require(user, Action.TOOL_USE, tool_id, tool_ids=tools)
    if not tools[tool_id].available:
        raise HTTPException(503, "One of this tool's skill files is missing on the server")
    ready(db, tools[tool_id], user)
    conv = Conversation(user_id=user.id, skill_id=tool_id, title=title_from(text),
                        model=_checked_model(tools[tool_id], model))
    db.add(conv)
    db.flush()
    return conv, start_turn(db, queue, user, conv, text)


def create_test(db: Session, queue: RunQueue, s: Settings, user: User, tool_id: str, text: str
                ) -> tuple[Conversation, Run]:
    """A private test chat on a tool's draft. Only the person who starts it sees it; its runs count against the
    tool's caps like any other."""
    draft = _draft_for(db, s, user, tool_id)
    ready(db, draft, user)
    conv = Conversation(user_id=user.id, skill_id=tool_id, title=title_from(text), mode="test", target_tool_id=tool_id)
    db.add(conv)
    db.flush()
    return conv, start_turn(db, queue, user, conv, text)


def create_build(db: Session, queue: RunQueue, tools: dict[str, Tool], user: User, tool_id: str, text: str
                 ) -> tuple[Conversation, Run]:
    """A chat with the tool builder about one tool's draft (started if the tool has none)."""
    from platform_api.db import ToolRow
    from platform_api.services import tool_builder
    builder = next((t for t in tools.values() if t.kind == "builder"), None)
    if builder is None:
        raise HTTPException(503, "The tool builder is not set up on this server")
    row = db.get(ToolRow, tool_id)
    if row is None or row.kind != "tool":
        raise HTTPException(404, "Unknown tool")
    require(user, Action.TOOL_MANAGE, row)
    if row.draft_version_id is None:
        tool_builder.start_edit(db, user, tool_id)
    ready(db, builder, user)
    conv = Conversation(user_id=user.id, skill_id=builder.id, title=title_from(text), mode="build",
                        target_tool_id=tool_id)
    db.add(conv)
    db.flush()
    return conv, start_turn(db, queue, user, conv, text)


def _draft_for(db: Session, s: Settings, user: User, tool_id: str) -> Tool:
    from platform_api.db import ToolRow
    from platform_api.services.tool_registry import draft_tool
    row = db.get(ToolRow, tool_id)
    if row is None:
        raise HTTPException(404, "Unknown tool")
    require(user, Action.TOOL_MANAGE, row)
    draft = draft_tool(db, s, tool_id)
    if draft is None:
        raise HTTPException(409, "This tool has no draft to test. Its draft was published or discarded.")
    return draft


def send(db: Session, queue: RunQueue, tools: dict[str, Tool], user: User, cid: str, text: str,
         s: Settings | None = None) -> Run:
    conv = get_own(db, user, cid, Action.CONVERSATION_WRITE)
    if conv.mode == "test":
        from platform_api.config import get_settings
        ready(db, _draft_for(db, s or get_settings(), user, conv.skill_id), user)
        return start_turn(db, queue, user, conv, text)
    if conv.mode == "build":
        from platform_api.db import ToolRow
        row = db.get(ToolRow, conv.target_tool_id or "")
        if row is None or conv.skill_id not in tools:
            raise HTTPException(404, "Unknown tool")
        require(user, Action.TOOL_MANAGE, row)
        if row.draft_version_id is None:
            raise HTTPException(409, "This tool's draft was published or discarded. Start a new builder chat.")
        ready(db, tools[conv.skill_id], user)
        return start_turn(db, queue, user, conv, text)
    if conv.skill_id not in tools:
        raise HTTPException(404, "Unknown tool")
    require(user, Action.TOOL_USE, conv.skill_id, tool_ids=tools)
    ready(db, tools[conv.skill_id], user)
    return start_turn(db, queue, user, conv, text)


def _checked_model(tool: Tool, model: str) -> str:
    """Empty means the tool's default (which follows later changes to it)."""
    if not model or model == tool.model:
        return ""
    if model not in tool.allowed_models:
        raise HTTPException(400, f"{tool.name} can use: {', '.join(tool.public()['models'])}")
    return model


def set_model(db: Session, tools: dict[str, Tool], user: User, cid: str, model: str) -> dict[str, Any]:
    conv = get_own(db, user, cid, Action.CONVERSATION_WRITE)
    tool = tools.get(conv.skill_id)
    if tool is None:
        raise HTTPException(404, "Unknown tool")
    conv.model = _checked_model(tool, model)
    db.commit()
    return {"id": conv.id, "model": conv.model or tool.model}


def ready(db: Session, tool: Tool, user: User) -> None:
    """Refuse before queueing when the run could not reach Claude (no fallback to any other credential) or this
    month's budget is used up."""
    reason = claude_access.missing_reason(db, tool, user) or spend.refusal(tool, spend.budget(db, tool, user))
    if reason:
        raise HTTPException(409, reason)


def detail(db: Session, queue: RunQueue, conv: Conversation) -> dict[str, Any]:
    cid = conv.id
    messages = db.scalars(select(Message).where(Message.conversation_id == cid).order_by(Message.id)).all()
    runs = db.scalars(select(Run).where(Run.conversation_id == cid).order_by(Run.created_at)).all()
    events = db.scalars(select(RunEvent).where(RunEvent.conversation_id == cid,
                                               RunEvent.kind.in_(EVENT_KINDS_IN_HISTORY))
                        .order_by(RunEvent.id)).all()
    proposals = db.scalars(select(Proposal).where(Proposal.conversation_id == cid).order_by(Proposal.created_at)).all()
    by_run: dict[str, list[dict[str, Any]]] = {}
    for e in events:
        by_run.setdefault(e.run_id, []).append({"id": e.id, "kind": e.kind, **e.payload})
    last_event = db.scalar(select(func.max(RunEvent.id)).where(RunEvent.conversation_id == cid)) or 0
    return {
        "id": conv.id, "skillId": conv.skill_id, "title": conv.title, "busy": run_queue.is_busy(db, cid),
        "model": conv.model, "mode": conv.mode, "targetToolId": conv.target_tool_id,
        "lastEventId": last_event,
        "messages": [{"id": m.id, "role": m.role, "content": m.content, "runId": m.run_id, "at": iso(m.created_at)}
                     for m in messages],
        "runs": [{"id": r.id, "status": r.status, "error": r.error, "durationMs": r.duration_ms, "costUsd": r.cost_usd,
                  "toolCalls": r.tool_calls, "guardBlocks": r.guard_blocks, "codeShas": r.code_shas,
                  "events": by_run.get(r.id, []), "startedAt": iso(r.started_at)} for r in runs],
        "proposals": [proposal_out(p) for p in proposals],
    }


def events_after(db: Session, cid: str, last: int, limit: int = 200) -> list[tuple[int, str, dict[str, Any], str]]:
    rows = db.scalars(select(RunEvent).where(RunEvent.conversation_id == cid, RunEvent.id > last)
                      .order_by(RunEvent.id).limit(limit)).all()
    return [(e.id, e.kind, e.payload, e.run_id) for e in rows]


def archive(db: Session, user: User, cid: str) -> None:
    conv = get_own(db, user, cid, Action.CONVERSATION_WRITE)
    conv.archived = True
    db.commit()


def output_dir(data_dir: Path, cid: str) -> Path:
    return data_dir / "conversations" / cid / "out"


def list_files(data_dir: Path, cid: str) -> list[dict[str, Any]]:
    out = output_dir(data_dir, cid)
    if not out.exists():
        return []
    return sorted([{"name": p.name, "size": p.stat().st_size, "modified": p.stat().st_mtime} for p in out.iterdir()
                   if p.is_file()], key=lambda x: -x["modified"])


def file_path(data_dir: Path, cid: str, name: str) -> Path:
    if not FILE_NAME.fullmatch(name) or ".." in name:
        raise HTTPException(400, "Bad file name")
    path = output_dir(data_dir, cid) / name
    if not path.is_file():
        raise HTTPException(404, "File not found")
    return path
