"""Approving or discarding drafts a run proposed."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import User
from platform_api.deps import current_user, get_db, settings, tools, vault
from platform_api.schemas import Approve
from platform_api.security import Vault
from platform_api.services import proposals
from platform_api.tools import Tool

router = APIRouter(prefix="/api/proposals", tags=["proposals"])


@router.post("/{pid}/approve")
def approve(pid: str, body: Approve, user: User = Depends(current_user), db: Session = Depends(get_db),
            s: Settings = Depends(settings), v: Vault = Depends(vault),
            all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return proposals.approve(db, s, v, all_tools, user, pid, body.body)


@router.post("/{pid}/discard")
def discard(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return proposals.discard(db, user, pid)

