"""Who may do what. Every permission decision in the API goes through this module.

Deny by default: an action that is not listed here is refused. Routers call `require(...)`; services may call
`can(...)` when they need a yes/no answer. Phase 1 (teams and team admins) extends the rules here and nowhere else.
"""
from __future__ import annotations

from collections.abc import Iterable
from enum import Enum

from fastapi import HTTPException

from platform_api.db import Conversation, Proposal, User

EVERYONE: set[str] = set()      # tool ids open to every signed-in user (filled at startup from the manifests)


class Action(str, Enum):
    TOOL_USE = "tool.use"
    CONVERSATION_READ = "conversation.read"
    CONVERSATION_WRITE = "conversation.write"
    PROPOSAL_DECIDE = "proposal.decide"
    ADMIN_USERS = "admin.users"
    ADMIN_TOOLS = "admin.tools"
    ADMIN_REPORTS = "admin.reports"
    ADMIN_KNOWLEDGE = "admin.knowledge"


_ADMIN_ACTIONS = {Action.ADMIN_USERS, Action.ADMIN_TOOLS, Action.ADMIN_REPORTS, Action.ADMIN_KNOWLEDGE}


def allowed_tool_ids(user: User, all_ids: Iterable[str]) -> list[str]:
    """Tool ids this user may use. Admins: all. Others: their role's tools, their own grants, and open tools."""
    ids = list(all_ids)
    if user.is_admin:
        return ids
    granted = ({rs.skill_id for rs in (user.role.skills if user.role else [])}
               | {us.skill_id for us in user.extra_skills} | EVERYONE)
    return [i for i in ids if i in granted]


def can(user: User, action: Action, resource: object = None, *, tool_ids: Iterable[str] = ()) -> bool:
    if user.disabled:
        return False
    if action in _ADMIN_ACTIONS:
        return bool(user.is_admin)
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
    raise HTTPException(403, "Admins only")
