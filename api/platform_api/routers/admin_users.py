"""Admin: users, roles and access requests."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import User
from platform_api.deps import allowed, get_db, settings, tools
from platform_api.policy import Action
from platform_api.schemas import AdminUserIn, AdminUserPatch, Decision, RoleIn
from platform_api.services import users
from platform_api.tools import Tool

router = APIRouter(prefix="/api/admin", tags=["admin"])
admin_only = allowed(Action.ADMIN_USERS)


@router.get("/users")
def list_users(_: User = Depends(admin_only), db: Session = Depends(get_db),
               all_tools: dict[str, Tool] = Depends(tools)) -> list[dict]:
    return users.list_users(db, all_tools)


@router.post("/users")
def add_user(body: AdminUserIn, admin: User = Depends(admin_only), db: Session = Depends(get_db),
             all_tools: dict[str, Tool] = Depends(tools), s: Settings = Depends(settings)) -> dict:
    return users.add_user(db, all_tools, admin, body, s.allowed_domain)


@router.patch("/users/{uid}")
def change_user(uid: int, body: AdminUserPatch, admin: User = Depends(admin_only), db: Session = Depends(get_db),
                all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return users.change_user(db, all_tools, admin, uid, body)


@router.get("/roles")
def list_roles(_: User = Depends(admin_only), db: Session = Depends(get_db)) -> list[dict]:
    return users.list_roles(db)


@router.post("/roles")
def create_role(body: RoleIn, admin: User = Depends(admin_only), db: Session = Depends(get_db),
                all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return users.create_role(db, all_tools, admin, body)


@router.put("/roles/{rid}")
def update_role(rid: int, body: RoleIn, admin: User = Depends(admin_only), db: Session = Depends(get_db),
                all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return users.update_role(db, all_tools, admin, rid, body)


@router.delete("/roles/{rid}")
def delete_role(rid: int, admin: User = Depends(admin_only), db: Session = Depends(get_db)) -> dict:
    return users.delete_role(db, admin, rid)


@router.get("/requests")
def pending_requests(_: User = Depends(admin_only), db: Session = Depends(get_db)) -> list[dict]:
    return users.pending_requests(db)


@router.post("/requests/{rid}")
def decide_request(rid: int, body: Decision, admin: User = Depends(admin_only), db: Session = Depends(get_db)) -> dict:
    return users.decide_request(db, admin, rid, body.decision)
