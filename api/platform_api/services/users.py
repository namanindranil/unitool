"""Users, roles and access requests."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platform_api.db import AccessRequest, Role, RoleSkill, User, UserSkill, audit
from platform_api.policy import allowed_tool_ids
from platform_api.presenters import iso, user_out
from platform_api.schemas import AdminUserIn, AdminUserPatch, RoleIn
from platform_api.tools import Tool


def list_users(db: Session, tools: dict[str, Tool]) -> list[dict[str, Any]]:
    return [user_out(u, list(tools)) for u in db.scalars(select(User).order_by(User.name))]


def add_user(db: Session, tools: dict[str, Tool], admin: User, body: AdminUserIn, allowed_domain: str
             ) -> dict[str, Any]:
    email = body.email.strip().lower()
    if not email.endswith("@" + allowed_domain):
        raise HTTPException(400, f"Only @{allowed_domain} accounts")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "User already exists")
    u = User(email=email, name=body.name or email.split("@")[0], role_id=body.roleId, is_admin=body.isAdmin)
    db.add(u)
    db.flush()
    audit(db, "user_added", user_id=admin.id, target=email, outcome="ok", role=body.roleId, admin=body.isAdmin)
    db.commit()
    db.refresh(u)
    return user_out(u, list(tools))


def change_user(db: Session, tools: dict[str, Tool], admin: User, uid: int, body: AdminUserPatch) -> dict[str, Any]:
    u = db.get(User, uid)
    if u is None:
        raise HTTPException(404, "User not found")
    changes: dict[str, Any] = {}
    if body.clearRole:
        u.role_id, changes["role"] = None, None
    elif body.roleId is not None:
        if db.get(Role, body.roleId) is None:
            raise HTTPException(400, "Unknown role")
        u.role_id, changes["role"] = body.roleId, body.roleId
    if body.isAdmin is not None:
        if u.id == admin.id and not body.isAdmin:
            raise HTTPException(400, "You cannot remove your own admin rights")
        u.is_admin, changes["admin"] = body.isAdmin, body.isAdmin
    if body.disabled is not None:
        if u.id == admin.id:
            raise HTTPException(400, "You cannot disable yourself")
        u.disabled, changes["disabled"] = body.disabled, body.disabled
    if body.extraSkills is not None:
        valid = [sid for sid in body.extraSkills if sid in tools]
        u.extra_skills = [UserSkill(user_id=u.id, skill_id=sid) for sid in sorted(set(valid))]
        changes["extraSkills"] = valid
    audit(db, "user_changed", user_id=admin.id, target=u.email, outcome="ok", **changes)
    db.commit()
    db.refresh(u)
    return user_out(u, list(tools))


def list_roles(db: Session) -> list[dict[str, Any]]:
    counts: dict[int | None, int] = {rid: n for rid, n in db.execute(
        select(User.role_id, func.count()).group_by(User.role_id)).all()}
    return [{"id": r.id, "name": r.name, "description": r.description, "skills": [x.skill_id for x in r.skills],
             "userCount": counts.get(r.id, 0)} for r in db.scalars(select(Role).order_by(Role.name))]


def create_role(db: Session, tools: dict[str, Tool], admin: User, body: RoleIn) -> dict[str, Any]:
    if db.scalar(select(Role).where(Role.name == body.name)):
        raise HTTPException(409, "A role with that name exists")
    r = Role(name=body.name, description=body.description)
    r.skills = [RoleSkill(skill_id=s) for s in sorted(set(body.skills)) if s in tools]
    db.add(r)
    audit(db, "role_created", user_id=admin.id, target=body.name, outcome="ok", skills=body.skills)
    db.commit()
    return {"id": r.id}


def update_role(db: Session, tools: dict[str, Tool], admin: User, rid: int, body: RoleIn) -> dict[str, Any]:
    r = db.get(Role, rid)
    if r is None:
        raise HTTPException(404, "Role not found")
    r.name, r.description = body.name, body.description
    r.skills = [RoleSkill(role_id=r.id, skill_id=s) for s in sorted(set(body.skills)) if s in tools]
    audit(db, "role_changed", user_id=admin.id, target=body.name, outcome="ok", skills=body.skills)
    db.commit()
    return {"ok": True}


def delete_role(db: Session, admin: User, rid: int) -> dict[str, Any]:
    r = db.get(Role, rid)
    if r is None:
        raise HTTPException(404, "Role not found")
    audit(db, "role_deleted", user_id=admin.id, target=r.name, outcome="ok")
    db.delete(r)
    db.commit()
    return {"ok": True}


def request_access(db: Session, tools: dict[str, Tool], user: User, tool_id: str) -> dict[str, Any]:
    if tool_id not in tools:
        raise HTTPException(404, "Unknown tool")
    if tool_id in allowed_tool_ids(user, tools):
        return {"ok": True, "granted": True}
    exists = db.scalar(select(AccessRequest).where(AccessRequest.user_id == user.id, AccessRequest.skill_id == tool_id,
                                                   AccessRequest.status == "pending"))
    if not exists:
        db.add(AccessRequest(user_id=user.id, skill_id=tool_id))
        audit(db, "access_requested", user_id=user.id, skill_id=tool_id, outcome="pending")
        db.commit()
    return {"ok": True}


def pending_requests(db: Session) -> list[dict[str, Any]]:
    rows = db.scalars(select(AccessRequest).where(AccessRequest.status == "pending").order_by(AccessRequest.created_at))
    return [{"id": r.id, "skillId": r.skill_id, "createdAt": iso(r.created_at),
             "user": {"id": r.user.id, "name": r.user.name, "email": r.user.email,
                      "role": r.user.role.name if r.user.role else None, "roleId": r.user.role_id}} for r in rows]


def decide_request(db: Session, admin: User, rid: int, decision: str) -> dict[str, Any]:
    r = db.get(AccessRequest, rid)
    if r is None or r.status != "pending":
        raise HTTPException(404, "Request not found")
    u = r.user
    if decision == "grant_user":
        if r.skill_id not in {x.skill_id for x in u.extra_skills}:
            u.extra_skills.append(UserSkill(user_id=u.id, skill_id=r.skill_id))
        r.status = "granted"
    elif decision == "grant_role":
        if u.role is None:
            raise HTTPException(400, "The user has no role; grant to the user instead")
        if r.skill_id not in {x.skill_id for x in u.role.skills}:
            u.role.skills.append(RoleSkill(role_id=u.role.id, skill_id=r.skill_id))
        r.status = "granted"
    else:
        r.status = "declined"
    r.decided_by = admin.id
    audit(db, "access_decided", user_id=admin.id, skill_id=r.skill_id, target=u.email, outcome=r.status,
          decision=decision)
    db.commit()
    return {"ok": True, "status": r.status}
