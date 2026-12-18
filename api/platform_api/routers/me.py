"""The signed-in user, the tools they can see, and access requests."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import AccessRequest, User
from platform_api.deps import current_user, get_db, settings, tools
from platform_api.policy import Action, allowed_tool_ids, require
from platform_api.presenters import user_out
from platform_api.schemas import CapRequestIn
from platform_api.services import claude_access, connections, spend, users
from platform_api.tools import Tool

router = APIRouter(prefix="/api", tags=["me"])


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db),
       all_tools: dict[str, Tool] = Depends(tools), s: Settings = Depends(settings)) -> dict:
    usable = [i for i, t in all_tools.items() if t.kind == "tool"]      # the tool builder is reached from Tools
    out = {**user_out(user, usable, s.admin_emails), **connections.me_connections(db, user)}
    if user.is_super_admin:
        from platform_api.break_glass import last_use
        out["breakGlassLastUse"] = last_use(db)          # shown as a banner to every super admin
    return out


@router.get("/skills")
def list_tools(user: User = Depends(current_user), db: Session = Depends(get_db),
               all_tools: dict[str, Tool] = Depends(tools)) -> list[dict]:
    mine = set(allowed_tool_ids(user, all_tools))
    pending = {r.skill_id for r in db.scalars(select(AccessRequest).where(AccessRequest.user_id == user.id,
                                                                          AccessRequest.status == "pending"))}
    money = spend.budgets(db, all_tools, user, mine)
    return [{**t.public(), "granted": t.id in mine, "requested": t.id in pending,
             "claudeBlocked": claude_access.missing_reason(db, t, user) if t.id in mine else None,
             "budget": money[t.id].out() if t.id in money else None}
            for t in all_tools.values() if t.kind == "tool"]


@router.post("/skills/{tool_id}/cap-requests")
def request_more(tool_id: str, body: CapRequestIn, user: User = Depends(current_user), db: Session = Depends(get_db),
                 all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    if tool_id not in all_tools:
        raise HTTPException(404, "Unknown tool")
    require(user, Action.TOOL_USE, tool_id, tool_ids=all_tools)
    return spend.request_more(db, all_tools[tool_id], user, body.amount, body.reason)


@router.post("/skills/{tool_id}/request")
def request_access(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db),
                   all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return users.request_access(db, all_tools, user, tool_id)
