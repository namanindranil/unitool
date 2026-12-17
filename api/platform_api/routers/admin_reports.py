"""Admin: usage and audit log."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from platform_api.db import User
from platform_api.deps import allowed, get_db, tools
from platform_api.policy import Action
from platform_api.services import reports
from platform_api.tools import Tool

router = APIRouter(prefix="/api/admin", tags=["admin"])
admin_only = allowed(Action.ADMIN_REPORTS)


@router.get("/usage")
def usage(days: int = 30, _: User = Depends(admin_only), db: Session = Depends(get_db),
          all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return reports.usage(db, all_tools, days)


@router.get("/audit")
def audit_log(limit: int = 200, action: str = "", _: User = Depends(admin_only),
              db: Session = Depends(get_db)) -> list[dict]:
    return reports.audit_log(db, limit, action)
