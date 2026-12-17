"""Admin: users (super admins) and access requests (super admins decide; team admins see their team's)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import User
from platform_api.deps import allowed, get_db, settings, tools
from platform_api.policy import Action
from platform_api.schemas import AdminUserIn, AdminUserPatch, Decision
from platform_api.services import users
from platform_api.tools import Tool

router = APIRouter(prefix="/api/admin", tags=["admin"])
super_only = allowed(Action.ADMIN_USERS)


@router.get("/users")
def list_users(admin: User = Depends(super_only), db: Session = Depends(get_db),
               all_tools: dict[str, Tool] = Depends(tools), s: Settings = Depends(settings)) -> list[dict]:
    return users.list_users(db, all_tools, admin, s.admin_emails)


@router.post("/users")
def add_user(body: AdminUserIn, admin: User = Depends(super_only), db: Session = Depends(get_db),
             all_tools: dict[str, Tool] = Depends(tools), s: Settings = Depends(settings)) -> dict:
    return users.add_user(db, all_tools, admin, body, s.allowed_domain, s.admin_emails)


@router.patch("/users/{uid}")
def change_user(uid: int, body: AdminUserPatch, admin: User = Depends(super_only), db: Session = Depends(get_db),
                all_tools: dict[str, Tool] = Depends(tools), s: Settings = Depends(settings)) -> dict:
    return users.change_user(db, all_tools, admin, uid, body, s.admin_emails)


@router.get("/requests")
def pending_requests(viewer: User = Depends(allowed(Action.ADMIN_AREA)), db: Session = Depends(get_db)) -> list[dict]:
    return users.pending_requests(db, viewer)


@router.post("/requests/{rid}")
def decide_request(rid: int, body: Decision, admin: User = Depends(super_only), db: Session = Depends(get_db)) -> dict:
    return users.decide_request(db, admin, rid, body.decision)

