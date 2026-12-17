"""Google sign-in (OpenID Connect), restricted to one Workspace domain, plus a localhost-only dev login."""
from __future__ import annotations

import time

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from platform_api.config import get_settings
from platform_api.db import User, audit, now
from platform_api.rbac import get_db
from platform_api.web_security import ensure_csrf

router = APIRouter()
oauth = OAuth()
_registered = False


def _google():
    global _registered
    s = get_settings()
    if not s.google_enabled:
        raise HTTPException(503, "Google sign-in is not configured (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)")
    if not _registered:
        oauth.register("google", client_id=s.google_client_id, client_secret=s.google_client_secret,
                       server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
                       client_kwargs={"scope": "openid email profile", "prompt": "select_account"})
        _registered = True
    return oauth.google


def sign_in(db: Session, request: Request, email: str, name: str, picture: str = "", method: str = "google") -> User:
    s = get_settings()
    email = email.strip().lower()
    if not email.endswith("@" + s.allowed_domain):
        audit(db, "sign_in", target=email, outcome="denied", reason="domain", method=method)
        db.commit()
        raise HTTPException(403, f"Only @{s.allowed_domain} accounts can sign in")
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email, name=name or email.split("@")[0])
        db.add(user)
    if user.disabled:
        raise HTTPException(403, "Your account is disabled. Ask an admin.")
    if email in s.admin_emails:
        user.is_admin = True
    user.name = name or user.name
    user.picture = picture or user.picture
    user.last_seen_at = now()
    db.flush()
    audit(db, "sign_in", user_id=user.id, target=email, outcome="ok", method=method)
    db.commit()
    request.session.clear()
    request.session["uid"] = user.id
    request.session["iat"] = int(time.time())      # absolute expiry: see rbac.current_user
    ensure_csrf(request.session)
    return user


@router.get("/auth/config")
def auth_config():
    s = get_settings()
    return {"google": s.google_enabled, "devLogin": s.dev_login, "domain": s.allowed_domain}


@router.get("/auth/login")
async def login(request: Request):
    return await _google().authorize_redirect(request, get_settings().base_url + "/auth/callback",
                                              hd=get_settings().allowed_domain)


@router.get("/auth/callback")
async def callback(request: Request, db: Session = Depends(get_db)):
    try:
        token = await _google().authorize_access_token(request)
    except OAuthError as exc:
        raise HTTPException(400, f"Google sign-in failed: {exc.error}") from exc
    info = token.get("userinfo") or {}
    if not info.get("email_verified"):
        raise HTTPException(403, "Google account email is not verified")
    if info.get("hd", "").lower() != get_settings().allowed_domain:
        raise HTTPException(403, f"Use your @{get_settings().allowed_domain} Google account")
    sign_in(db, request, info["email"], info.get("name", ""), info.get("picture", ""))
    return RedirectResponse("/")


class DevLogin(BaseModel):
    email: str
    name: str = ""


@router.post("/auth/dev-login")
def dev_login(body: DevLogin, request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    host = request.client.host if request.client else ""
    # Dev login exists only in local and test environments (settings refuse DEV_LOGIN elsewhere), and only for
    # requests from this machine.
    if not s.dev_login or s.env not in ("local", "test") or host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(404, "Not found")
    user = sign_in(db, request, body.email, body.name, method="dev")
    return {"ok": True, "id": user.id}


@router.post("/auth/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}
