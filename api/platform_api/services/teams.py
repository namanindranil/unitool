"""Teams and their members.

Every user is in exactly one team. New users start in the system team "Unassigned", which has only the tools open to
everyone. Super admins create teams, choose each team's tools and appoint team admins. A team admin can pull people
from Unassigned into their own team and send them back, but cannot take members from another team.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platform_api.db import UNASSIGNED_TEAM, AccessRequest, Team, TeamTool, ToolShare, User, UserSkill, audit
from platform_api.policy import Action, require
from platform_api.presenters import iso
from platform_api.tools import Tool


def unassigned_team(db: Session) -> Team:
    team = db.scalar(select(Team).where(Team.system.is_(True), Team.name == UNASSIGNED_TEAM))
    if team is None:                       # created by migration 0004; recreated if someone removed it by hand
        team = Team(name=UNASSIGNED_TEAM, system=True,
                    description="People not yet in a team. They can use only the tools open to everyone.")
        db.add(team)
        db.flush()
    return team


def get_team(db: Session, team_id: int) -> Team:
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(404, "Team not found")
    return team


def leaving(db: Session, user: User, old_team_id: int | None) -> None:
    """Someone leaves a team: grants they had through that team's shares go with it."""
    if old_team_id is None:
        return
    shares = select(ToolShare.id).where(ToolShare.to_team_id == old_team_id)
    db.execute(sql_delete(UserSkill).where(UserSkill.user_id == user.id, UserSkill.share_id.in_(shares)))


def team_out(t: Team, member_count: int) -> dict[str, Any]:
    return {"id": t.id, "name": t.name, "description": t.description, "system": t.system,
            "tools": sorted(x.tool_id for x in t.tools), "memberCount": member_count, "createdAt": iso(t.created_at)}


def member_out(u: User) -> dict[str, Any]:
    return {"id": u.id, "name": u.name, "email": u.email, "role": u.role, "disabled": u.disabled,
            "lastSeenAt": iso(u.last_seen_at)}


def visible_teams(db: Session, viewer: User) -> list[dict[str, Any]]:
    counts: dict[int, int] = {tid: n for tid, n in db.execute(
        select(User.team_id, func.count()).group_by(User.team_id)).all()}
    q = select(Team).order_by(Team.system.desc(), Team.name)
    if not viewer.is_super_admin:
        q = q.where(Team.id == viewer.team_id)
    return [team_out(t, counts.get(t.id, 0)) for t in db.scalars(q)]


def detail(db: Session, viewer: User, team: Team) -> dict[str, Any]:
    require(viewer, Action.TEAM_VIEW, team)
    members = list(db.scalars(select(User).where(User.team_id == team.id).order_by(User.name)))
    unassigned = unassigned_team(db)
    candidates = list(db.scalars(select(User).where(User.team_id == unassigned.id, User.disabled.is_(False))
                                 .order_by(User.name)))
    ids = [m.id for m in members]
    requests: list[AccessRequest] = list(db.scalars(select(AccessRequest).where(
        AccessRequest.status == "pending", AccessRequest.user_id.in_(ids)))) if ids else []
    return {**team_out(team, len(members)), "members": [member_out(m) for m in members],
            "candidates": [member_out(c) for c in candidates if c.id != viewer.id or viewer.is_super_admin],
            "pendingRequests": [{"id": r.id, "skillId": r.skill_id, "createdAt": iso(r.created_at),
                                 "user": member_out(r.user)} for r in requests]}


def _clean_tools(tool_ids: list[str], tools: dict[str, Tool]) -> list[str]:
    return sorted({t for t in tool_ids if t in tools})


def create(db: Session, tools: dict[str, Tool], admin: User, name: str, description: str,
           tool_ids: list[str]) -> dict[str, Any]:
    require(admin, Action.ADMIN_TEAMS)
    name = name.strip()
    if not name or name.lower() == UNASSIGNED_TEAM.lower():
        raise HTTPException(400, "Choose another team name")
    if db.scalar(select(Team).where(func.lower(Team.name) == name.lower())):
        raise HTTPException(409, "A team with that name exists")
    team = Team(name=name, description=description.strip())
    team.tools = [TeamTool(tool_id=t) for t in _clean_tools(tool_ids, tools)]
    db.add(team)
    db.flush()
    audit(db, "team_created", user_id=admin.id, target=name, outcome="ok", tools=[t.tool_id for t in team.tools])
    db.commit()
    return team_out(team, 0)


def update(db: Session, tools: dict[str, Tool], admin: User, team: Team, name: str | None, description: str | None,
           tool_ids: list[str] | None) -> dict[str, Any]:
    require(admin, Action.ADMIN_TEAMS)
    changes: dict[str, Any] = {}
    if name is not None and name.strip() != team.name:
        if team.system:
            raise HTTPException(400, "The Unassigned team cannot be renamed")
        name = name.strip()
        if not name or db.scalar(select(Team).where(func.lower(Team.name) == name.lower(), Team.id != team.id)):
            raise HTTPException(409, "A team with that name exists")
        changes["name"] = [team.name, name]
        team.name = name
    if description is not None:
        team.description = description.strip()
    if tool_ids is not None:
        new = _clean_tools(tool_ids, tools)
        changes["tools"] = new
        via = {g.tool_id: g.share_id for g in team.tools}     # keep grants that came through a share linked to it
        team.tools = [TeamTool(team_id=team.id, tool_id=t, share_id=via.get(t)) for t in new]
    audit(db, "team_changed", user_id=admin.id, target=team.name, outcome="ok", **changes)
    db.commit()
    db.refresh(team)
    count = db.scalar(select(func.count()).select_from(User).where(User.team_id == team.id)) or 0
    return team_out(team, count)


def delete(db: Session, admin: User, team: Team) -> dict[str, Any]:
    """Delete a team. Its members move to Unassigned (team admins become members)."""
    require(admin, Action.ADMIN_TEAMS)
    if team.system:
        raise HTTPException(400, "The Unassigned team cannot be deleted")
    unassigned = unassigned_team(db)
    moved = 0
    for u in db.scalars(select(User).where(User.team_id == team.id)):
        leaving(db, u, team.id)
        u.team_id = unassigned.id
        if u.role == "team_admin":
            u.role = "member"
        moved += 1
    audit(db, "team_deleted", user_id=admin.id, target=team.name, outcome="ok", moved_to_unassigned=moved)
    db.delete(team)
    db.commit()
    return {"ok": True, "movedToUnassigned": moved}


def add_member(db: Session, actor: User, team: Team, user_id: int) -> dict[str, Any]:
    require(actor, Action.TEAM_MEMBERS, team)
    if team.system:
        raise HTTPException(400, "Use remove to send someone back to Unassigned")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    if user.team_id == team.id:
        return member_out(user)
    from_team = db.get(Team, user.team_id)
    if not actor.is_super_admin and not (from_team and from_team.system):
        raise HTTPException(403, "That person is in another team. Ask a super admin to move them.")
    if user.role == "team_admin":
        user.role = "member"               # admin of their old team only
    leaving(db, user, user.team_id)
    user.team_id = team.id
    audit(db, "team_member_added", user_id=actor.id, target=user.email, outcome="ok", team=team.name,
          from_team=from_team.name if from_team else None)
    db.commit()
    return member_out(user)


def remove_member(db: Session, actor: User, team: Team, user_id: int) -> dict[str, Any]:
    require(actor, Action.TEAM_MEMBERS, team)
    user = db.get(User, user_id)
    if user is None or user.team_id != team.id:
        raise HTTPException(404, "Not a member of this team")
    if user.id == actor.id:
        raise HTTPException(400, "You cannot remove yourself from your team")
    if user.role == "team_admin" and not actor.is_super_admin:
        raise HTTPException(403, "Only a super admin can remove a team admin")
    unassigned = unassigned_team(db)
    leaving(db, user, user.team_id)
    user.team_id = unassigned.id
    if user.role == "team_admin":
        user.role = "member"
    audit(db, "team_member_removed", user_id=actor.id, target=user.email, outcome="ok", team=team.name)
    db.commit()
    return member_out(user)
