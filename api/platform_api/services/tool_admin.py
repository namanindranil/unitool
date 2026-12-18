"""Managing one tool: its settings, who may use it, and admin-to-admin shares.

Who does what (policy.Action.TOOL_MANAGE = super admins and admins of the team that owns the tool):

- Owning team's admins: the tool's model, allowed models, Claude access, caps and key; grant it to their own team or
  to members of their team; share it with a named admin of another team; revoke shares.
- Receiving admin (named in a share): accept or decline it. Once accepted, any admin of the receiving team grants it
  to their team or to members of it, and may set a lower monthly cap for their members (never a higher one).
- Super admins: all of the above for every tool, and whether a tool is open to everyone.

Revoking a share removes every grant made through it.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import (
    SpendCap,
    Team,
    TeamTool,
    ToolRow,
    ToolSettingChange,
    ToolShare,
    User,
    UserSkill,
    audit,
    now,
)
from platform_api.policy import Action, can, require
from platform_api.presenters import iso
from platform_api.services import claude_access, spend
from platform_api.tools import MODEL_IDS, MODEL_OPTIONS, Tool

MAX_CAP = 10_000.0


def _person(u: User | None) -> dict[str, Any] | None:
    return {"id": u.id, "name": u.name, "email": u.email} if u else None


# ---------- settings ----------

def managed_list(db: Session, s: Settings, user: User, tools: dict[str, Tool]) -> dict[str, Any]:
    """The tools this person manages (published ones, and drafts never published), with what the page shows.
    The tool builder itself is listed for super admins, so its key and caps can be set."""
    from platform_api.services.tool_registry import draft_tool
    mine = [t for t in tools.values() if can(user, Action.TOOL_MANAGE, t) and (t.kind == "tool" or user.is_super_admin)]
    for row in db.scalars(select(ToolRow).where(ToolRow.status == "draft").order_by(ToolRow.name)):
        if can(user, Action.TOOL_MANAGE, row):
            d = draft_tool(db, s, row.id)
            if d is not None:
                mine.append(d)
    return {"tools": [settings_out(db, t) for t in mine], "modelOptions": MODEL_OPTIONS,
            "canCreate": can(user, Action.TOOL_CREATE)}


def settings_out(db: Session, tool: Tool) -> dict[str, Any]:
    row = db.get(ToolRow, tool.id)
    assert row is not None
    users = {u.id: u for u in db.scalars(select(User))}
    teams = {t.id: t for t in db.scalars(select(Team))}
    team_grants = db.scalars(select(TeamTool).where(TeamTool.tool_id == tool.id)).all()
    user_grants = db.scalars(select(UserSkill).where(UserSkill.skill_id == tool.id)).all()
    shares = db.scalars(select(ToolShare).where(ToolShare.tool_id == tool.id, ToolShare.status.in_(
        ("pending", "accepted"))).order_by(ToolShare.created_at)).all()
    overrides = db.scalars(select(SpendCap).where(SpendCap.tool_id == tool.id)).all()
    history = db.scalars(select(ToolSettingChange).where(ToolSettingChange.tool_id == tool.id)
                         .order_by(ToolSettingChange.id.desc()).limit(20)).all()
    members = [u for u in users.values() if u.team_id == tool.owner_team_id and not u.disabled]
    return {
        **tool.public(), "ownerTeamId": tool.owner_team_id, "status": row.status,
        "hasDraft": row.draft_version_id is not None, "defaultModel": row.default_model,
        "allowedModels": list(row.allowed_models or []), "perUserCap": row.per_user_monthly_cap,
        "toolCap": row.tool_monthly_cap, "key": claude_access.key_status(row),
        "toolSpent": round(spend.spent(db, tool.id), 2),
        "teams": [{"id": g.team_id, "name": teams[g.team_id].name if g.team_id in teams else "?",
                   "viaShare": g.share_id} for g in team_grants],
        "people": [{**(_person(users.get(g.user_id)) or {"id": g.user_id}), "viaShare": g.share_id}
                   for g in user_grants],
        "shares": [share_out(s, users, teams, tool) for s in shares],
        "overrides": [{**(_person(users.get(o.user_id)) or {"id": o.user_id}), "monthlyCap": o.monthly_cap,
                       "reason": o.reason, "updatedAt": iso(o.updated_at)} for o in overrides],
        "teamMembers": [_person(u) for u in sorted(members, key=lambda u: u.name.lower())],
        "history": [{"id": h.id, "at": iso(h.at), "field": h.field, "from": h.old_value, "to": h.new_value,
                     "user": _person(users.get(h.user_id)) if h.user_id else None} for h in history],
    }


def share_targets(db: Session, tool: Tool) -> list[dict[str, Any]]:
    """Every team, and whether it has this tool: owns it, has it, is waiting on a share, or does not have it.
    A share still goes to one admin of the team: the team's admins are listed so one can be chosen."""
    grants = {g.team_id: g for g in db.scalars(select(TeamTool).where(TeamTool.tool_id == tool.id))}
    shares = {s.to_team_id: s for s in db.scalars(select(ToolShare).where(
        ToolShare.tool_id == tool.id, ToolShare.status.in_(("pending", "accepted"))))}
    people = db.scalars(select(UserSkill).where(UserSkill.skill_id == tool.id)).all()
    users = {u.id: u for u in db.scalars(select(User).where(User.disabled.is_(False)))}
    out = []
    for team in db.scalars(select(Team).where(Team.system.is_(False)).order_by(Team.name)):
        admins = sorted((u for u in users.values() if u.team_id == team.id and u.role == "team_admin"),
                        key=lambda u: u.name.lower())
        share = shares.get(team.id)
        if team.id == tool.owner_team_id:
            access = "owner"
        elif share is not None:
            access = "shared" if share.status == "accepted" else "pending"
        elif team.id in grants:
            access = "granted"
        else:
            access = "none"
        some = sum(1 for g in people if g.user_id in users and users[g.user_id].team_id == team.id)
        out.append({"id": team.id, "name": team.name, "access": access, "peopleWithAccess": some,
                    "admins": [_person(u) for u in admins],
                    "shareWith": _person(users.get(share.to_user_id)) if share is not None else None,
                    "canShare": access == "none" and bool(admins)})
    return out


def update_settings(db: Session, actor: User, tool: Tool, changes: dict[str, Any]) -> dict[str, Any]:
    row = db.get(ToolRow, tool.id)
    assert row is not None
    new: dict[str, Any] = {}
    if "everyone" in changes and changes["everyone"] is not None:
        require(actor, Action.ADMIN_TOOLS)              # opening a tool to the whole company is a super admin call
        new["everyone"] = bool(changes["everyone"])
    if changes.get("defaultModel") is not None:
        if changes["defaultModel"] not in MODEL_IDS:
            raise HTTPException(400, f"Model must be one of {sorted(MODEL_IDS)}")
        new["default_model"] = changes["defaultModel"]
    if changes.get("allowedModels") is not None:
        bad = set(changes["allowedModels"]) - MODEL_IDS
        if bad:
            raise HTTPException(400, f"Unknown models: {sorted(bad)}")
        new["allowed_models"] = sorted(set(changes["allowedModels"]))
    if changes.get("claudeMode") is not None:
        if changes["claudeMode"] not in claude_access.MODES:
            raise HTTPException(400, f"Claude access must be one of {list(claude_access.MODES)}")
        new["claude_mode"] = changes["claudeMode"]
    for field, col in (("perUserCap", "per_user_monthly_cap"), ("toolCap", "tool_monthly_cap")):
        if changes.get(field) is not None:
            value = float(changes[field])
            if not 0 <= value <= MAX_CAP:
                raise HTTPException(400, f"Caps must be between 0 and {MAX_CAP:g} dollars a month")
            new[col] = value
    per_user = new.get("per_user_monthly_cap", row.per_user_monthly_cap)
    if per_user > new.get("tool_monthly_cap", row.tool_monthly_cap):
        raise HTTPException(400, "The per-person cap cannot be higher than the tool's cap")
    changed = {}
    for col, value in new.items():
        old = getattr(row, col)
        if old != value:
            setattr(row, col, value)
            changed[col] = value
            db.add(ToolSettingChange(tool_id=tool.id, field=col, old_value=_text(old), new_value=_text(value),
                                     user_id=actor.id))
    if changed:
        row.updated_at = now()
        audit(db, "tool_settings_changed", user_id=actor.id, skill_id=tool.id, target=tool.name, outcome="ok",
              **{k: v for k, v in changed.items()})
        db.commit()
    return {"ok": True, "changed": sorted(changed)}


def _text(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(v)
    return "" if v is None else str(v)


# ---------- grants by the owning team ----------

def grant_team(db: Session, actor: User, tool: Tool, team_id: int, on: bool) -> dict[str, Any]:
    """Owning team's admins grant to their own team; super admins to any team."""
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(404, "No such team")
    if not actor.is_super_admin and team.id != tool.owner_team_id:
        raise HTTPException(403, "Share the tool with that team's admin instead")
    return _set_team_grant(db, actor, tool, team, on, share_id=None)


def grant_person(db: Session, actor: User, tool: Tool, user_id: int, on: bool) -> dict[str, Any]:
    person = db.get(User, user_id)
    if person is None:
        raise HTTPException(404, "No such person")
    if not actor.is_super_admin and person.team_id != tool.owner_team_id:
        raise HTTPException(403, "You can grant this tool only to people in your team")
    return _set_person_grant(db, actor, tool, person, on, share_id=None)


def _set_team_grant(db: Session, actor: User, tool: Tool, team: Team, on: bool, share_id: int | None
                    ) -> dict[str, Any]:
    grant = db.get(TeamTool, (team.id, tool.id))
    if on and grant is None:
        db.add(TeamTool(team_id=team.id, tool_id=tool.id, share_id=share_id))
    elif not on and grant is not None and (share_id is None or grant.share_id == share_id):
        db.delete(grant)
    audit(db, "tool_granted" if on else "tool_ungranted", user_id=actor.id, skill_id=tool.id, target=team.name,
          outcome="ok", scope="team", share=share_id)
    db.commit()
    return {"teamId": team.id, "granted": on}


def _set_person_grant(db: Session, actor: User, tool: Tool, person: User, on: bool, share_id: int | None
                      ) -> dict[str, Any]:
    grant = db.get(UserSkill, (person.id, tool.id))
    if on and grant is None:
        db.add(UserSkill(user_id=person.id, skill_id=tool.id, share_id=share_id))
    elif not on and grant is not None and (share_id is None or grant.share_id == share_id):
        db.delete(grant)
    audit(db, "tool_granted" if on else "tool_ungranted", user_id=actor.id, skill_id=tool.id, target=person.email,
          outcome="ok", scope="person", share=share_id)
    db.commit()
    return {"userId": person.id, "granted": on}


# ---------- shares: one admin to one admin ----------

def share_out(s: ToolShare, users: dict[int, User], teams: dict[int, Team], tool: Tool | None = None
              ) -> dict[str, Any]:
    return {"id": s.id, "toolId": s.tool_id, "tool": tool.name if tool else s.tool_id, "status": s.status,
            "from": _person(users.get(s.from_user_id)), "to": _person(users.get(s.to_user_id)),
            "team": {"id": s.to_team_id, "name": teams[s.to_team_id].name if s.to_team_id in teams else "?"},
            "teamCap": s.team_cap, "createdAt": iso(s.created_at), "decidedAt": iso(s.decided_at)}


def share(db: Session, actor: User, tool: Tool, to_user_id: int | None, to_team_id: int | None = None
          ) -> dict[str, Any]:
    """Share with a team, through one of its admins: the only one, or the one chosen when it has several."""
    if to_user_id is None:
        team = db.get(Team, to_team_id) if to_team_id else None
        if team is None or team.system:
            raise HTTPException(404, "No such team")
        admins = db.scalars(select(User).where(User.team_id == team.id, User.role == "team_admin",
                                               User.disabled.is_(False))).all()
        if not admins:
            raise HTTPException(400, f"{team.name} has no team admin to accept it. Ask a super admin to appoint one.")
        if len(admins) > 1:
            raise HTTPException(400, f"{team.name} has several admins: choose who receives it.")
        to_user_id = admins[0].id
    to = db.get(User, to_user_id)
    if to is None or to.disabled:
        raise HTTPException(404, "No such person")
    if not to.is_team_admin or to.team is None or to.team.system:
        raise HTTPException(400, "Share with an admin of another team")
    if to.team_id == tool.owner_team_id:
        raise HTTPException(400, "That person is in the team that owns this tool")
    live = db.scalar(select(ToolShare).where(ToolShare.tool_id == tool.id, ToolShare.to_team_id == to.team_id,
                                             ToolShare.status.in_(("pending", "accepted"))))
    if live is not None:
        raise HTTPException(409, f"{to.team.name} already has this tool shared with it ({live.status})")
    s = ToolShare(tool_id=tool.id, from_user_id=actor.id, to_user_id=to.id, to_team_id=to.team_id)
    db.add(s)
    db.flush()
    audit(db, "tool_shared", user_id=actor.id, skill_id=tool.id, target=to.email, outcome="pending", share=s.id)
    db.commit()
    return share_out(s, {actor.id: actor, to.id: to}, {to.team.id: to.team}, tool)


def revoke(db: Session, actor: User, tool: Tool, share_id: int) -> dict[str, Any]:
    s = db.get(ToolShare, share_id)
    if s is None or s.tool_id != tool.id or s.status in ("revoked", "declined"):
        raise HTTPException(404, "No such share")
    s.status, s.decided_at = "revoked", now()
    removed_teams = len(db.scalars(select(TeamTool).where(TeamTool.share_id == s.id)).all())
    removed_people = len(db.scalars(select(UserSkill).where(UserSkill.share_id == s.id)).all())
    db.execute(delete(TeamTool).where(TeamTool.share_id == s.id))
    db.execute(delete(UserSkill).where(UserSkill.share_id == s.id))
    audit(db, "tool_share_revoked", user_id=actor.id, skill_id=tool.id, target=str(s.to_team_id), outcome="ok",
          share=s.id, removed_teams=removed_teams, removed_people=removed_people)
    db.commit()
    return {"id": s.id, "status": s.status}


def _share_for_recipient(db: Session, actor: User, share_id: int, *, deciding: bool) -> ToolShare:
    """Deciding: only the named admin (or a super admin). Granting after acceptance: any admin of that team."""
    s = db.get(ToolShare, share_id)
    if s is None:
        raise HTTPException(404, "No such share")
    if actor.is_super_admin:
        return s
    if deciding and s.to_user_id != actor.id:
        raise HTTPException(404, "No such share")
    if not deciding and not (actor.is_team_admin and actor.team_id == s.to_team_id):
        raise HTTPException(404, "No such share")
    return s


def incoming(db: Session, actor: User, tools: dict[str, Tool]) -> list[dict[str, Any]]:
    q = select(ToolShare).where(ToolShare.status.in_(("pending", "accepted")))
    if not actor.is_super_admin:
        mine = ToolShare.to_user_id == actor.id
        if actor.is_team_admin:          # other admins of the receiving team manage it once accepted
            mine = mine | ((ToolShare.to_team_id == actor.team_id) & (ToolShare.status == "accepted"))
        q = q.where(mine)
    rows = db.scalars(q.order_by(ToolShare.created_at)).all()
    users = {u.id: u for u in db.scalars(select(User))}
    teams = {t.id: t for t in db.scalars(select(Team))}
    out = []
    for s in rows:
        item = share_out(s, users, teams, tools.get(s.tool_id))
        item["teamGranted"] = db.get(TeamTool, (s.to_team_id, s.tool_id)) is not None
        item["people"] = [_person(users.get(g.user_id)) for g in
                          db.scalars(select(UserSkill).where(UserSkill.share_id == s.id))]
        item["members"] = [_person(u) for u in sorted(users.values(), key=lambda u: u.name.lower())
                           if u.team_id == s.to_team_id and not u.disabled]
        out.append(item)
    return out


def decide(db: Session, actor: User, share_id: int, accept: bool) -> dict[str, Any]:
    s = _share_for_recipient(db, actor, share_id, deciding=True)
    if s.status != "pending":
        raise HTTPException(409, f"This share is already {s.status}")
    s.status, s.decided_at = ("accepted" if accept else "declined"), now()
    audit(db, "tool_share_decided", user_id=actor.id, skill_id=s.tool_id, target=str(s.to_team_id),
          outcome=s.status, share=s.id)
    db.commit()
    return {"id": s.id, "status": s.status}


def _accepted(db: Session, actor: User, share_id: int, tools: dict[str, Tool]) -> tuple[ToolShare, Tool]:
    s = _share_for_recipient(db, actor, share_id, deciding=False)
    if s.status != "accepted":
        raise HTTPException(409, "Accept the share first")
    tool = tools.get(s.tool_id)
    if tool is None:
        raise HTTPException(404, "This tool is no longer published")
    return s, tool


def share_grant_team(db: Session, actor: User, share_id: int, on: bool, tools: dict[str, Tool]) -> dict[str, Any]:
    s, tool = _accepted(db, actor, share_id, tools)
    team = db.get(Team, s.to_team_id)
    assert team is not None
    return _set_team_grant(db, actor, tool, team, on, share_id=s.id)


def share_grant_person(db: Session, actor: User, share_id: int, user_id: int, on: bool, tools: dict[str, Tool]
                       ) -> dict[str, Any]:
    s, tool = _accepted(db, actor, share_id, tools)
    person = db.get(User, user_id)
    if person is None or person.team_id != s.to_team_id:
        raise HTTPException(403, "You can grant this tool only to people in your team")
    return _set_person_grant(db, actor, tool, person, on, share_id=s.id)


def share_cap(db: Session, actor: User, share_id: int, cap: float | None, tools: dict[str, Tool]) -> dict[str, Any]:
    s, tool = _accepted(db, actor, share_id, tools)
    if cap is not None and cap > tool.per_user_cap:
        raise HTTPException(400, f"You can only lower the cap: {tool.name} allows ${tool.per_user_cap:g} a person")
    old = s.team_cap
    s.team_cap = cap
    audit(db, "tool_share_cap_set", user_id=actor.id, skill_id=tool.id, target=str(s.to_team_id), outcome="ok",
          share=s.id, old=old, new=cap)
    db.commit()
    return {"id": s.id, "teamCap": cap}
