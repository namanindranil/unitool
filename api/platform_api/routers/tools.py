"""One tool's settings, managed by admins of the team that owns it (and super admins)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import User
from platform_api.deps import current_user, get_db, settings, tools, vault
from platform_api.policy import Action, require
from platform_api.schemas import (
    CapDecisionIn,
    DraftIn,
    FileIn,
    GrantIn,
    NewToolIn,
    PublishIn,
    ShareCapIn,
    ShareDecisionIn,
    ShareIn,
    ToolKeyIn,
    ToolSettingsIn,
    UserCapIn,
)
from platform_api.security import Vault
from platform_api.services import claude_access, spend, tool_admin, tool_builder
from platform_api.tools import Tool

router = APIRouter(prefix="/api", tags=["tools"])


@router.get("/tools/managed")
def managed_tools(user: User = Depends(current_user), db: Session = Depends(get_db),
                  all_tools: dict[str, Tool] = Depends(tools), s: Settings = Depends(settings)) -> dict:
    return tool_admin.managed_list(db, s, user, all_tools)


def managed(tool_id: str, user: User, all_tools: dict[str, Tool], db: Session | None = None) -> Tool:
    """A tool this person manages: published, or (for its settings before the first publish) a draft."""
    tool = all_tools.get(tool_id)
    if tool is None and db is not None:
        from platform_api.config import get_settings
        from platform_api.services.tool_registry import draft_tool
        tool = draft_tool(db, get_settings(), tool_id)
    if tool is None:
        raise HTTPException(404, "Unknown tool")
    require(user, Action.TOOL_MANAGE, tool)
    return tool


@router.put("/tools/{tool_id}/claude-key")
def set_key(tool_id: str, body: ToolKeyIn, user: User = Depends(current_user), db: Session = Depends(get_db),
            all_tools: dict[str, Tool] = Depends(tools), v: Vault = Depends(vault)) -> dict:
    return claude_access.set_tool_key(db, v, user, managed(tool_id, user, all_tools, db), body.key)


@router.delete("/tools/{tool_id}/claude-key")
def clear_key(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db),
              all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return claude_access.clear_tool_key(db, user, managed(tool_id, user, all_tools, db))


@router.get("/tools/{tool_id}/cap-requests")
def cap_requests(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db),
                 all_tools: dict[str, Tool] = Depends(tools)) -> list[dict]:
    return spend.pending_requests(db, managed(tool_id, user, all_tools, db))


@router.post("/tools/{tool_id}/cap-requests/{request_id}")
def decide_cap_request(tool_id: str, request_id: int, body: CapDecisionIn, user: User = Depends(current_user),
                       db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return spend.decide_request(db, user, managed(tool_id, user, all_tools, db), request_id, body.grant, body.amount)


@router.put("/tools/{tool_id}/caps/{user_id}")
def set_user_cap(tool_id: str, user_id: int, body: UserCapIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return spend.set_user_cap(db, user, managed(tool_id, user, all_tools, db), user_id, body.monthlyCap, body.reason)


@router.patch("/tools/{tool_id}")
def update_settings(tool_id: str, body: ToolSettingsIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.update_settings(db, user, managed(tool_id, user, all_tools, db), body.model_dump(exclude_unset=True))


@router.put("/tools/{tool_id}/grants/teams/{team_id}")
def grant_team(tool_id: str, team_id: int, body: GrantIn, user: User = Depends(current_user),
               db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.grant_team(db, user, managed(tool_id, user, all_tools, db), team_id, body.on)


@router.put("/tools/{tool_id}/grants/people/{user_id}")
def grant_person(tool_id: str, user_id: int, body: GrantIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.grant_person(db, user, managed(tool_id, user, all_tools, db), user_id, body.on)


@router.get("/tools/{tool_id}/share-targets")
def share_targets(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db),
                  all_tools: dict[str, Tool] = Depends(tools)) -> list[dict]:
    return tool_admin.share_targets(db, managed(tool_id, user, all_tools, db))


@router.post("/tools/{tool_id}/shares")
def share(tool_id: str, body: ShareIn, user: User = Depends(current_user), db: Session = Depends(get_db),
          all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    if body.toUserId is None and body.toTeamId is None:
        raise HTTPException(400, "Choose a team")
    return tool_admin.share(db, user, managed(tool_id, user, all_tools, db), body.toUserId, body.toTeamId)


@router.delete("/tools/{tool_id}/shares/{share_id}")
def revoke_share(tool_id: str, share_id: int, user: User = Depends(current_user), db: Session = Depends(get_db),
                 all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return tool_admin.revoke(db, user, managed(tool_id, user, all_tools, db), share_id)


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


# ---------- building: drafts, files, publishing and versions ----------

@router.post("/tools")
def create_tool(body: NewToolIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return tool_builder.create(db, user, body.model_dump())


@router.get("/tools/{tool_id}/draft")
def get_draft(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return tool_builder.get(db, user, tool_id)


@router.post("/tools/{tool_id}/draft")
def start_draft(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return tool_builder.start_edit(db, user, tool_id)


@router.patch("/tools/{tool_id}/draft")
def update_draft(tool_id: str, body: DraftIn, user: User = Depends(current_user), db: Session = Depends(get_db)
                 ) -> dict:
    return tool_builder.update(db, user, tool_id, body.model_dump(exclude_unset=True))


@router.put("/tools/{tool_id}/draft/files")
def write_file(tool_id: str, body: FileIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return tool_builder.write_file(db, user, tool_id, body.path, body.content)


@router.delete("/tools/{tool_id}/draft/files")
def delete_file(tool_id: str, path: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return tool_builder.delete_file(db, user, tool_id, path)


@router.delete("/tools/{tool_id}/draft")
def discard_draft(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return tool_builder.discard(db, user, tool_id)


@router.post("/tools/{tool_id}/publish")
def publish(tool_id: str, body: PublishIn, user: User = Depends(current_user), db: Session = Depends(get_db),
            s: Settings = Depends(settings)) -> dict:
    return tool_builder.publish(db, s, user, tool_id, body.grantTeam)


@router.get("/tools/{tool_id}/versions")
def versions(tool_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return tool_builder.versions(db, user, tool_id)


@router.post("/tools/{tool_id}/versions/{number}/restore")
def restore(tool_id: str, number: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return tool_builder.restore(db, user, tool_id, number)
