"""Users, their role and team, per-user tool grants, and access requests.

Role rules (super admins only change roles):
- Nobody changes their own role or disables themselves.
- Super admins listed in SUPER_ADMIN_EMAILS are pinned: the app cannot demote or disable them.
- Unitool never goes below two active super admins once it has two: the last two cannot be demoted or disabled.
- A team admin is admin of their own team; the Unassigned team has no admins.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platform_api.break_glass import BREAK_GLASS_DOMAIN
from platform_api.db import AccessRequest, Team, TeamTool, User, UserSkill, audit
from platform_api.policy import Action, allowed_tool_ids, require
from platform_api.presenters import iso, user_out
from platform_api.schemas import AdminUserIn, AdminUserPatch
from platform_api.services.teams import get_team, leaving, unassigned_team
from platform_api.tools import Tool

MIN_SUPER_ADMINS = 2


def list_users(db: Session, tools: dict[str, Tool], viewer: User, pinned: frozenset[str]) -> list[dict[str, Any]]:
    require(viewer, Action.ADMIN_USERS)
    return [user_out(u, list(tools), pinned) for u in db.scalars(select(User).order_by(User.name))]


def _active_super_admins(db: Session) -> int:
    # Break-glass accounts are not people: they never count towards the minimum.
    return db.scalar(select(func.count()).select_from(User).where(
        User.role == "super_admin", User.disabled.is_(False),
        User.email.not_like(f"%@{BREAK_GLASS_DOMAIN}"))) or 0


def _check_super_admin_floor(db: Session, target: User) -> None:
    if target.role == "super_admin" and not target.disabled and _active_super_admins(db) <= MIN_SUPER_ADMINS:
        raise HTTPException(409, f"Unitool needs at least {MIN_SUPER_ADMINS} super admins. Make someone else a "
                                 "super admin first.")


def add_user(db: Session, tools: dict[str, Tool], admin: User, body: AdminUserIn, allowed_domain: str,
             pinned: frozenset[str]) -> dict[str, Any]:
    require(admin, Action.ADMIN_USERS)
    email = body.email.strip().lower()
    if not email.endswith("@" + allowed_domain):
        raise HTTPException(400, f"Only @{allowed_domain} accounts")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "User already exists")
    team = get_team(db, body.teamId) if body.teamId else unassigned_team(db)
    if body.role == "team_admin" and team.system:
        raise HTTPException(400, "Put a team admin in a team other than Unassigned")
    u = User(email=email, name=body.name or email.split("@")[0], team_id=team.id, role=body.role)
    db.add(u)
    db.flush()
    audit(db, "user_added", user_id=admin.id, target=email, outcome="ok", team=team.name, role=body.role)
    db.commit()
    db.refresh(u)
    return user_out(u, list(tools), pinned)


def change_user(db: Session, tools: dict[str, Tool], admin: User, uid: int, body: AdminUserPatch,
                pinned: frozenset[str]) -> dict[str, Any]:
    require(admin, Action.ADMIN_USERS)
    u = db.get(User, uid)
    if u is None:
        raise HTTPException(404, "User not found")
    changes: dict[str, Any] = {}
    if body.teamId is not None and body.teamId != u.team_id:
        team = get_team(db, body.teamId)
        changes["team"] = team.name
        leaving(db, u, u.team_id)
        u.team_id = team.id
        if u.role == "team_admin":
            u.role = "member"                       # admin of the old team only
            changes["role"] = "member"
    if body.role is not None and body.role != u.role:
        if u.id == admin.id:
            raise HTTPException(400, "You cannot change your own role")
        if u.email in pinned and body.role != "super_admin":
            raise HTTPException(400, "This super admin is set in the server configuration (SUPER_ADMIN_EMAILS)")
        if u.role == "super_admin":
            _check_super_admin_floor(db, u)
        current_team = db.get(Team, u.team_id)
        if body.role == "team_admin" and (current_team is None or current_team.system):
            raise HTTPException(400, "Move them into a team first; Unassigned has no admins")
        u.role, changes["role"] = body.role, body.role
    if body.disabled is not None and body.disabled != u.disabled:
        if u.id == admin.id:
            raise HTTPException(400, "You cannot disable yourself")
        if body.disabled and u.email in pinned:
            raise HTTPException(400, "This super admin is set in the server configuration (SUPER_ADMIN_EMAILS)")
        if body.disabled:
            _check_super_admin_floor(db, u)
        u.disabled, changes["disabled"] = body.disabled, body.disabled
    if body.extraSkills is not None:
        valid = sorted({sid for sid in body.extraSkills if sid in tools})
        u.extra_skills = [UserSkill(user_id=u.id, skill_id=sid) for sid in valid]
        changes["extraSkills"] = valid
    audit(db, "user_changed", user_id=admin.id, target=u.email, outcome="ok", **changes)
    db.commit()
    db.refresh(u)
    return user_out(u, list(tools), pinned)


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


def pending_requests(db: Session, viewer: User) -> list[dict[str, Any]]:
    """Super admins see every pending request; team admins see their own team's (to follow up, not to decide)."""
    require(viewer, Action.ADMIN_AREA)
    q = select(AccessRequest).where(AccessRequest.status == "pending").order_by(AccessRequest.created_at)
    if not viewer.is_super_admin:
        q = q.join(User, User.id == AccessRequest.user_id).where(User.team_id == viewer.team_id)
    return [{"id": r.id, "skillId": r.skill_id, "createdAt": iso(r.created_at),
             "user": {"id": r.user.id, "name": r.user.name, "email": r.user.email,
                      "team": r.user.team.name if r.user.team else None, "teamId": r.user.team_id}}
            for r in db.scalars(q)]


def decide_request(db: Session, admin: User, rid: int, decision: str) -> dict[str, Any]:
    require(admin, Action.ADMIN_USERS)
    r = db.get(AccessRequest, rid)
    if r is None or r.status != "pending":
        raise HTTPException(404, "Request not found")
    u = r.user
    if decision == "grant_user":
        if r.skill_id not in {x.skill_id for x in u.extra_skills}:
            u.extra_skills.append(UserSkill(user_id=u.id, skill_id=r.skill_id))
        r.status = "granted"
    elif decision == "grant_team":
        team = u.team
        if team is None or team.system:
            raise HTTPException(400, "They are not in a team yet; grant it to them, or move them into a team first")
        if r.skill_id not in {x.tool_id for x in team.tools}:
            team.tools.append(TeamTool(team_id=team.id, tool_id=r.skill_id))
        r.status = "granted"
    else:
        r.status = "declined"
    r.decided_by = admin.id
    audit(db, "access_decided", user_id=admin.id, skill_id=r.skill_id, target=u.email, outcome=r.status,
          decision=decision)
    db.commit()
    return {"ok": True, "status": r.status}
