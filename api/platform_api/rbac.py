"""Who may use which skill. Admins: every skill. Others: their role's skills plus per-user grants."""
from __future__ import annotations

import time

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from platform_api.config import get_settings
from platform_api.db import SessionLocal, User, now


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


EVERYONE: set[str] = set()      # tool ids open to every signed-in user (filled at startup from the manifests)


def allowed_skill_ids(user: User, all_ids: list[str]) -> list[str]:
    """Tool ids this user may use. Admins: all. Others: role tools + extra grants + tools open to everyone."""
    if user.is_admin:
        return list(all_ids)
    granted = ({rs.skill_id for rs in (user.role.skills if user.role else [])} | {us.skill_id for us in user.extra_skills}
               | EVERYONE)
    return [i for i in all_ids if i in granted]


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """The signed-in user, re-checked against the database on every request.

    Sessions expire a fixed number of hours after sign-in (SESSION_HOURS), however active the user is, so someone
    removed from Google Workspace cannot keep using an old session. A disabled user loses access immediately.
    """
    uid = request.session.get("uid")
    issued = request.session.get("iat")
    if uid and (not isinstance(issued, int) or time.time() - issued > get_settings().session_hours * 3600):
        request.session.clear()
        raise HTTPException(401, "Your session has expired. Sign in again.")
    user = db.get(User, uid) if uid else None
    if user is None or user.disabled:
        request.session.clear()
        raise HTTPException(401, "Sign in required")
    if user.last_seen_at is None or (now() - _aware(user.last_seen_at)).total_seconds() > 300:
        user.last_seen_at = now()
        db.commit()
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    return user


def require_skill(request: Request, user: User, skill_id: str) -> None:
    skills = request.app.state.skills
    if skill_id not in skills:
        raise HTTPException(404, "Unknown tool")
    if skill_id not in allowed_skill_ids(user, list(skills)):
        raise HTTPException(403, "You do not have access to this tool")


def _aware(dt):
    from datetime import timezone
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
