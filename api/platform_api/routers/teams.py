"""Teams: super admins manage all of them; a team admin sees and staffs their own team."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from platform_api.db import User
from platform_api.deps import allowed, get_db, tools
from platform_api.policy import Action, require
from platform_api.schemas import MemberIn, TeamIn, TeamPatch
from platform_api.services import reports
from platform_api.services import teams as svc
from platform_api.tools import Tool

router = APIRouter(prefix="/api/admin/teams", tags=["teams"])
admin_area = allowed(Action.ADMIN_AREA)


@router.get("")
def list_teams(viewer: User = Depends(admin_area), db: Session = Depends(get_db)) -> list[dict]:
    return svc.visible_teams(db, viewer)


@router.post("")
def create_team(body: TeamIn, admin: User = Depends(allowed(Action.ADMIN_TEAMS)), db: Session = Depends(get_db),
                all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return svc.create(db, all_tools, admin, body.name, body.description, body.tools)


@router.get("/{team_id}")
def team_detail(team_id: int, viewer: User = Depends(admin_area), db: Session = Depends(get_db)) -> dict:
    return svc.detail(db, viewer, svc.get_team(db, team_id))


@router.patch("/{team_id}")
def change_team(team_id: int, body: TeamPatch, admin: User = Depends(allowed(Action.ADMIN_TEAMS)),
                db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return svc.update(db, all_tools, admin, svc.get_team(db, team_id), body.name, body.description, body.tools)


@router.delete("/{team_id}")
def delete_team(team_id: int, admin: User = Depends(allowed(Action.ADMIN_TEAMS)), db: Session = Depends(get_db)) -> dict:
    return svc.delete(db, admin, svc.get_team(db, team_id))


@router.post("/{team_id}/members")
def add_member(team_id: int, body: MemberIn, actor: User = Depends(admin_area), db: Session = Depends(get_db)) -> dict:
    return svc.add_member(db, actor, svc.get_team(db, team_id), body.userId)


@router.delete("/{team_id}/members/{user_id}")
def remove_member(team_id: int, user_id: int, actor: User = Depends(admin_area), db: Session = Depends(get_db)) -> dict:
    return svc.remove_member(db, actor, svc.get_team(db, team_id), user_id)


@router.get("/{team_id}/usage")
def team_usage(team_id: int, days: int = 30, viewer: User = Depends(admin_area), db: Session = Depends(get_db),
               all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    team = svc.get_team(db, team_id)
    require(viewer, Action.TEAM_REPORTS, team)
    return reports.usage(db, all_tools, days, team_id=team.id)
