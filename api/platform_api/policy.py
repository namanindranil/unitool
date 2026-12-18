"""Who may do what. Every permission decision in the API goes through this module.

Roles: member, team admin (of their own team), super admin (everything). Deny by default: an action not listed here
is refused. Routers call `require(...)`; services may call `can(...)` for a yes/no answer.

| Action                     | Member   | Team admin          | Super admin |
|----------------------------|----------|---------------------|-------------|
| use a tool                 | granted  | granted             | all         |
| own chats and drafts       | own      | own                 | own         |
| open the admin area        | no       | yes                 | yes         |
| see a team, its members    | no       | own team            | any         |
| move people in or out      | no       | own team <-> Unassigned | any     |
| see usage (no chat text)   | no       | own team            | all         |
| a tool's settings and key  | no       | tools their team owns | any       |
| build tools, request connectors | no  | for their team      | yes         |
| review connectors          | no       | no                  | yes         |
| teams, roles, knowledge, audit | no   | no                  | yes         |
"""
from __future__ import annotations

from collections.abc import Iterable
from enum import Enum

from fastapi import HTTPException

from platform_api.db import Conversation, Proposal, Team, User

EVERYONE: set[str] = set()      # tool ids open to every signed-in user (filled at startup from the manifests)


class Action(str, Enum):
    TOOL_USE = "tool.use"
    CONVERSATION_READ = "conversation.read"
    CONVERSATION_WRITE = "conversation.write"
    PROPOSAL_DECIDE = "proposal.decide"
    ADMIN_AREA = "admin.area"                 # open the admin pages at all
    TEAM_VIEW = "team.view"                   # a team, its members, its access requests
    TEAM_MEMBERS = "team.members"             # move people between this team and Unassigned
    TEAM_REPORTS = "team.reports"             # a team's usage and cost, never chat text
    ADMIN_USERS = "admin.users"               # roles, disabling, per-user grants, access decisions
    ADMIN_TEAMS = "admin.teams"               # create, rename, delete teams; set their tools
    ADMIN_TOOLS = "admin.tools"               # every tool's settings, imports and reviews
    TOOL_MANAGE = "tool.manage"               # one tool's settings, key, caps and grants (its owning team's admins)
    TOOL_CREATE = "tool.create"               # start a new tool for one's team (team admins, super admins)
    CONNECTOR_REQUEST = "connector.request"   # ask for a new connector (team admins, super admins)
    ADMIN_REPORTS = "admin.reports"           # every team's usage, and the audit log
    ADMIN_KNOWLEDGE = "admin.knowledge"


_SUPER_ONLY = {Action.ADMIN_USERS, Action.ADMIN_TEAMS, Action.ADMIN_TOOLS, Action.ADMIN_REPORTS,
               Action.ADMIN_KNOWLEDGE}
_TEAM_SCOPED = {Action.TEAM_VIEW, Action.TEAM_MEMBERS, Action.TEAM_REPORTS}


def allowed_tool_ids(user: User, all_ids: Iterable[str]) -> list[str]:
    """Tool ids this user may use. Super admins: all. Others: their team's tools, their own grants, open tools."""
    ids = list(all_ids)
    if user.is_super_admin:
        return ids
    team_tools = {t.tool_id for t in (user.team.tools if user.team else [])}
    granted = team_tools | {us.skill_id for us in user.extra_skills} | EVERYONE
    return [i for i in ids if i in granted]


def can(user: User, action: Action, resource: object = None, *, tool_ids: Iterable[str] = ()) -> bool:
    if user.disabled:
        return False
    if action in _SUPER_ONLY:
        return user.is_super_admin
    if action in (Action.ADMIN_AREA, Action.TOOL_CREATE, Action.CONNECTOR_REQUEST):
        return user.is_super_admin or user.is_team_admin
    if action in _TEAM_SCOPED:
        if not isinstance(resource, Team):
            return False
        if user.is_super_admin:
            return True
        return user.is_team_admin and resource.id == user.team_id and not resource.system
    if action is Action.TOOL_MANAGE:
        owner = getattr(resource, "owner_team_id", None)
        if owner is None:
            return False
        return user.is_super_admin or (user.is_team_admin and owner == user.team_id)
    if action is Action.TOOL_USE:
        return isinstance(resource, str) and resource in allowed_tool_ids(user, tool_ids)
    if action in (Action.CONVERSATION_READ, Action.CONVERSATION_WRITE):
        return isinstance(resource, Conversation) and resource.user_id == user.id and not resource.archived
    if action is Action.PROPOSAL_DECIDE:
        return isinstance(resource, Proposal) and resource.user_id == user.id
    return False


def require(user: User, action: Action, resource: object = None, *, tool_ids: Iterable[str] = ()) -> None:
    """Raise unless allowed. Objects the user may not see are reported as not found, so their existence is not
    revealed; actions on things the user can see but not do are reported as forbidden."""
    if can(user, action, resource, tool_ids=tool_ids):
        return
    if action in (Action.CONVERSATION_READ, Action.CONVERSATION_WRITE):
        raise HTTPException(404, "Conversation not found")
    if action is Action.PROPOSAL_DECIDE:
        raise HTTPException(404, "Draft not found")
    if action is Action.TOOL_USE:
        raise HTTPException(403, "You do not have access to this tool")
    if action in _TEAM_SCOPED:
        raise HTTPException(403, "Only this team's admins can do that")
    if action is Action.TOOL_MANAGE:
        raise HTTPException(403, "Only admins of the team that owns this tool can do that")
    if action in (Action.ADMIN_AREA, Action.TOOL_CREATE, Action.CONNECTOR_REQUEST):
        raise HTTPException(403, "Admins only")
    raise HTTPException(403, "Super admins only")
