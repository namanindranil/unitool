"""Per-tool settings admins change at runtime (today: the model), with a change history."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from platform_api.db import ToolRow, ToolSettingChange, User, audit, now
from platform_api.presenters import iso
from platform_api.tools import MODEL_IDS, MODEL_OPTIONS, Tool


def admin_list(db: Session, tools: dict[str, Tool]) -> dict[str, Any]:
    return {"tools": [{**t.public(), "manifestModel": t.recommended_model, "overridden": False}
                      for t in tools.values()], "modelOptions": MODEL_OPTIONS}


def set_model(db: Session, tools: dict[str, Tool], admin: User, tool_id: str, model: str) -> dict[str, Any]:
    tool = tools.get(tool_id)
    if tool is None:
        raise HTTPException(404, "Unknown tool")
    if model not in MODEL_IDS:
        raise HTTPException(400, f"Model must be one of {sorted(MODEL_IDS)}")
    row = db.get(ToolRow, tool_id)
    if row is None:
        raise HTTPException(404, "Unknown tool")
    old = row.default_model
    if old == model:
        return {"ok": True, "model": old, "changed": False}
    row.default_model, row.updated_at = model, now()
    db.add(ToolSettingChange(tool_id=tool_id, field="model", old_value=old, new_value=model, user_id=admin.id))
    audit(db, "tool_model_changed", user_id=admin.id, skill_id=tool_id, target=tool.name, outcome="ok",
          old=old, new=model)
    db.commit()
    return {"ok": True, "model": model, "changed": True}


def history(db: Session, tools: dict[str, Tool]) -> list[dict[str, Any]]:
    users = {u.id: u for u in db.scalars(select(User))}
    rows = db.scalars(select(ToolSettingChange).order_by(ToolSettingChange.id.desc()).limit(200))
    return [{"id": r.id, "at": iso(r.at), "toolId": r.tool_id,
             "tool": tools[r.tool_id].name if r.tool_id in tools else r.tool_id,
             "field": r.field, "from": r.old_value, "to": r.new_value,
             "user": ({"id": r.user_id, "name": users[r.user_id].name, "email": users[r.user_id].email}
                      if r.user_id in users else None)}
            for r in rows]
