"""Signing in: domain restriction, account creation on first sign-in, and the session that follows."""
from __future__ import annotations

import time

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import User, audit, now
from platform_api.services.teams import unassigned_team
from platform_api.web_security import ensure_csrf


def sign_in(db: Session, s: Settings, request: Request, email: str, name: str, picture: str = "",
            method: str = "google") -> User:
    email = email.strip().lower()
    if not email.endswith("@" + s.allowed_domain):
        audit(db, "sign_in", target=email, outcome="denied", reason="domain", method=method)
        db.commit()
        raise HTTPException(403, f"Only @{s.allowed_domain} accounts can sign in")
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email, name=name or email.split("@")[0], team_id=unassigned_team(db).id, role="member")
        db.add(user)
    if user.disabled:
        raise HTTPException(403, "Your account is disabled. Ask an admin.")
    if email in s.admin_emails:
        user.role = "super_admin"            # pinned by configuration
    user.name = name or user.name
    user.picture = picture or user.picture
    user.last_seen_at = now()
    db.flush()
    audit(db, "sign_in", user_id=user.id, target=email, outcome="ok", method=method)
    db.commit()
    request.session.clear()                         # new session on every sign-in (no session fixation)
    request.session["uid"] = user.id
    request.session["iat"] = int(time.time())       # absolute expiry: see deps.current_user
    ensure_csrf(request.session)
    return user
