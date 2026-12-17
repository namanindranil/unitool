"""A user's own connections (Claude, Jira, Kapture) and the status of shared ones."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import User
from platform_api.deps import current_user, get_db, repos, settings, tools, vault
from platform_api.repos import Repo
from platform_api.schemas import ClaudeTokenIn, JiraConnect, KaptureConnect
from platform_api.security import Vault
from platform_api.services import claude_access, connections
from platform_api.tools import Tool

router = APIRouter(prefix="/api", tags=["connections"])


@router.get("/me/claude")
def claude_status(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return claude_access.user_status(db, user)


@router.put("/me/claude")
def connect_claude(body: ClaudeTokenIn, user: User = Depends(current_user), db: Session = Depends(get_db),
                   v: Vault = Depends(vault)) -> dict:
    return claude_access.connect_user(db, v, user, body.token)


@router.delete("/me/claude")
def disconnect_claude(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return claude_access.disconnect_user(db, user)


@router.put("/me/jira")
def connect_jira(body: JiraConnect, user: User = Depends(current_user), db: Session = Depends(get_db),
                 s: Settings = Depends(settings), v: Vault = Depends(vault)) -> dict:
    return connections.connect_jira(db, s, v, user, body.email, body.token)


@router.delete("/me/jira")
def disconnect_jira(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return connections.disconnect_jira(db, user)


@router.put("/me/kapture")
def connect_kapture(body: KaptureConnect, user: User = Depends(current_user), db: Session = Depends(get_db),
                    v: Vault = Depends(vault)) -> dict:
    return connections.connect_kapture(db, v, user, body.username, body.password)


@router.delete("/me/kapture")
def disconnect_kapture(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return connections.disconnect_kapture(db, user)


@router.get("/connections")
def shared_connections(_: User = Depends(current_user), all_tools: dict[str, Tool] = Depends(tools),
                       all_repos: dict[str, Repo] = Depends(repos)) -> dict:
    return connections.shared_status(all_tools, all_repos)
