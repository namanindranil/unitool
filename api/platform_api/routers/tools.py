"""One tool's settings, managed by admins of the team that owns it (and super admins)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from platform_api.db import User
from platform_api.deps import current_user, get_db, tools, vault
from platform_api.policy import Action, require
from platform_api.schemas import (
    CapDecisionIn,
    GrantIn,
    ShareCapIn,
    ShareDecisionIn,
    ShareIn,
    ToolKeyIn,
    ToolSettingsIn,
    UserCapIn,
)
from platform_api.security import Vault
from platform_api.services import claude_access, spend, tool_admin
from platform_api.tools import Tool

router = APIRouter(prefix="/api", tags=["tools"])


@router.get("/tools/managed")
def managed_tools(user: User = Depends(current_user), db: Session = Depends(get_db),
                  all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.managed_list(db, user, all_tools)


def managed(tool_id: str, user: User, all_tools: dict[str, Tool]) -> Tool:
    tool = all_tools.get(tool_id)
    if tool is None:
        raise HTTPException(404, "Unknown tool")
    require(user, Action.TOOL_MANAGE, tool)
    return tool


@router.put("/tools/{tool_id}/claude-key")
def set_key(tool_id: str, body: ToolKeyIn, user: User = Depends(current_user), db: Session = Depends(get_db),
            all_tools: dict[str, Tool] = Depends(tools), v: Vault = Depends(vault)) -> dict:
    return claude_access.set_tool_key(db, v, user, managed(tool_id, user, all_tools), body.key)


@router.delete("/tools/{tool_id}/claude-key")
def clear_key(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db),
              all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return claude_access.clear_tool_key(db, user, managed(tool_id, user, all_tools))


@router.get("/tools/{tool_id}/cap-requests")
def cap_requests(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db),
                 all_tools: dict[str, Tool] = Depends(tools)) -> list[dict]:
    return spend.pending_requests(db, managed(tool_id, user, all_tools))


@router.post("/tools/{tool_id}/cap-requests/{request_id}")
def decide_cap_request(tool_id: str, request_id: int, body: CapDecisionIn, user: User = Depends(current_user),
                       db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return spend.decide_request(db, user, managed(tool_id, user, all_tools), request_id, body.grant, body.amount)


@router.put("/tools/{tool_id}/caps/{user_id}")
def set_user_cap(tool_id: str, user_id: int, body: UserCapIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return spend.set_user_cap(db, user, managed(tool_id, user, all_tools), user_id, body.monthlyCap, body.reason)


@router.patch("/tools/{tool_id}")
def update_settings(tool_id: str, body: ToolSettingsIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.update_settings(db, user, managed(tool_id, user, all_tools), body.model_dump(exclude_unset=True))


@router.put("/tools/{tool_id}/grants/teams/{team_id}")
def grant_team(tool_id: str, team_id: int, body: GrantIn, user: User = Depends(current_user),
               db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.grant_team(db, user, managed(tool_id, user, all_tools), team_id, body.on)


@router.put("/tools/{tool_id}/grants/people/{user_id}")
def grant_person(tool_id: str, user_id: int, body: GrantIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.grant_person(db, user, managed(tool_id, user, all_tools), user_id, body.on)


@router.get("/tools/{tool_id}/share-targets")
def share_targets(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db),
                  all_tools: dict[str, Tool] = Depends(tools)) -> list[dict]:
    return tool_admin.share_targets(db, managed(tool_id, user, all_tools))


@router.post("/tools/{tool_id}/shares")
def share(tool_id: str, body: ShareIn, user: User = Depends(current_user), db: Session = Depends(get_db),
          all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.share(db, user, managed(tool_id, user, all_tools), body.toUserId)


@router.delete("/tools/{tool_id}/shares/{share_id}")
def revoke_share(tool_id: str, share_id: int, user: User = Depends(current_user), db: Session = Depends(get_db),
                 all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.revoke(db, user, managed(tool_id, user, all_tools), share_id)


# ---------- the receiving side of a share ----------

@router.get("/shares")
def incoming_shares(user: User = Depends(current_user), db: Session = Depends(get_db),
                    all_tools: dict[str, Tool] = Depends(tools)) -> list[dict]:
    return tool_admin.incoming(db, user, all_tools)


@router.post("/shares/{share_id}/decision")
def decide_share(share_id: int, body: ShareDecisionIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict:
    return tool_admin.decide(db, user, share_id, body.accept)


@router.put("/shares/{share_id}/team")
def share_grant_team(share_id: int, body: GrantIn, user: User = Depends(current_user), db: Session = Depends(get_db),
                     all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.share_grant_team(db, user, share_id, body.on, all_tools)


@router.put("/shares/{share_id}/people/{user_id}")
def share_grant_person(share_id: int, user_id: int, body: GrantIn, user: User = Depends(current_user),
                       db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.share_grant_person(db, user, share_id, user_id, body.on, all_tools)


@router.put("/shares/{share_id}/cap")
def share_cap(share_id: int, body: ShareCapIn, user: User = Depends(current_user), db: Session = Depends(get_db),
              all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.share_cap(db, user, share_id, body.teamCap, all_tools)
