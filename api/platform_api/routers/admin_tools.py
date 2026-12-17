"""Admin: tool settings (model per tool) and their change history."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from platform_api.db import User
from platform_api.deps import allowed, get_db, tools
from platform_api.policy import Action
from platform_api.schemas import ToolModelIn
from platform_api.services import tool_settings
from platform_api.tools import Tool

router = APIRouter(prefix="/api/admin/tools", tags=["admin"])
admin_only = allowed(Action.ADMIN_TOOLS)


@router.get("")
def list_tools(_: User = Depends(admin_only), db: Session = Depends(get_db),
               all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_settings.admin_list(db, all_tools)


@router.put("/{tool_id}/model")
def set_model(tool_id: str, body: ToolModelIn, admin: User = Depends(admin_only), db: Session = Depends(get_db),
              all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_settings.set_model(db, all_tools, admin, tool_id, body.model)


@router.get("/history")
def history(_: User = Depends(admin_only), db: Session = Depends(get_db),
            all_tools: dict[str, Tool] = Depends(tools)) -> list[dict]:
    return tool_settings.history(db, all_tools)
