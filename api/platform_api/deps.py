"""FastAPI dependencies shared by every router: database session, signed-in user, permissions, app services."""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from platform_api.config import Settings, get_settings
from platform_api.db import SessionLocal, User, now
from platform_api.policy import Action, require
from platform_api.repos import Repo
from platform_api.security import Vault
from platform_api.services.runs import RunQueue
from platform_api.services.tool_registry import ToolRegistry
from platform_api.tools import Tool


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def settings() -> Settings:
    return get_settings()


def tools(request: Request, db: Session = Depends(get_db)) -> dict[str, Tool]:
    """Published tools, from the database (cached per process until a tool changes)."""
    registry: ToolRegistry = request.app.state.registry
    return registry.get(db)


def repos(request: Request) -> dict[str, Repo]:
    return request.app.state.repos


def vault(request: Request) -> Vault:
    return request.app.state.vault


def run_queue(request: Request) -> RunQueue:
    queue: RunQueue = request.app.state.queue
    return queue


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """The signed-in user, re-checked against the database on every request.

    Sessions expire a fixed number of hours after sign-in (SESSION_HOURS), however active the user is, so someone
    removed from Google Workspace cannot keep using an old session. A disabled user loses access immediately.
    """
    uid = request.session.get("uid")
    issued = request.session.get("iat")
    hours = min(get_settings().session_hours, int(request.session.get("max_h") or 24))   # break-glass: 1 hour
    if uid and (not isinstance(issued, int) or time.time() - issued > hours * 3600):
        request.session.clear()
        raise HTTPException(401, "Your session has expired. Sign in again.")
    user = db.get(User, uid) if uid else None
    if user is None or user.disabled:
        request.session.clear()
        raise HTTPException(401, "Sign in required")
    last = user.last_seen_at
    if last is None or (now() - (last if last.tzinfo else last.replace(tzinfo=now().tzinfo))).total_seconds() > 300:
        user.last_seen_at = now()
        db.commit()
    return user


def allowed(action: Action) -> Callable[..., User]:
    """Dependency that admits only users allowed to perform `action` (for actions not tied to one object)."""
    def check(user: User = Depends(current_user)) -> User:
        require(user, action)
        return user
    return check
