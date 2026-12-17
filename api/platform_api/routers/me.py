"""The signed-in user, the tools they can see, and access requests."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import AccessRequest, User
from platform_api.deps import current_user, get_db, settings, tools
from platform_api.policy import allowed_tool_ids
from platform_api.presenters import user_out
from platform_api.services import connections, tool_settings, users
from platform_api.tools import Tool

router = APIRouter(prefix="/api", tags=["me"])


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db),
       all_tools: dict[str, Tool] = Depends(tools), s: Settings = Depends(settings)) -> dict:
    out = {**user_out(user, list(all_tools), s.admin_emails), **connections.me_connections(db, user)}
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
    models = tool_settings.model_overrides(db)
    return [{**t.public(), "model": models.get(t.id, t.model), "granted": t.id in mine, "requested": t.id in pending}
            for t in all_tools.values()]


@router.post("/skills/{tool_id}/request")
def request_access(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db),
                   all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return users.request_access(db, all_tools, user, tool_id)
