"""Google sign-in (OpenID Connect) restricted to the Workspace domain, plus a dev login for local and test only."""
from __future__ import annotations

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from platform_api import break_glass
from platform_api.config import get_settings
from platform_api.deps import get_db, vault
from platform_api.schemas import BreakGlassLogin, DevLogin
from platform_api.security import Vault
from platform_api.services.accounts import sign_in

router = APIRouter(tags=["auth"])
oauth = OAuth()
_registered = False
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost", "testclient")


def _is_private(host: str) -> bool:
    """A private-network address, such as the Docker bridge in front of a local Compose stack."""
    import ipaddress
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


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


@router.get("/auth/config")
def auth_config() -> dict:
    s = get_settings()
    return {"google": s.google_enabled, "devLogin": s.dev_login and s.env in ("local", "test"),
            "domain": s.allowed_domain}


@router.get("/auth/login")
async def login(request: Request):
    s = get_settings()
    return await _google().authorize_redirect(request, s.base_url + "/auth/callback", hd=s.allowed_domain)


@router.get("/auth/callback")
async def callback(request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    try:
        token = await _google().authorize_access_token(request)
    except OAuthError as exc:
        raise HTTPException(400, f"Google sign-in failed: {exc.error}") from exc
    info = token.get("userinfo") or {}
    if not info.get("email_verified"):
        raise HTTPException(403, "Google account email is not verified")
    if info.get("hd", "").lower() != s.allowed_domain:
        raise HTTPException(403, f"Use your @{s.allowed_domain} Google account")
    sign_in(db, s, request, info["email"], info.get("name", ""), info.get("picture", ""))
    return RedirectResponse("/")


@router.post("/auth/dev-login")
def dev_login(body: DevLogin, request: Request, db: Session = Depends(get_db)) -> dict:
    s = get_settings()
    host = request.client.host if request.client else ""
    # Dev login exists only in local and test environments (settings refuse DEV_LOGIN elsewhere), and only for
    # requests from this machine.
    local = host in LOCAL_HOSTS or (s.dev_login_private_networks and _is_private(host))
    if not s.dev_login or s.env not in ("local", "test") or not local:
        raise HTTPException(404, "Not found")
    user = sign_in(db, s, request, body.email, body.name, method="dev")
    return {"ok": True, "id": user.id}


@router.post("/auth/break-glass")
def break_glass_login(body: BreakGlassLogin, request: Request, db: Session = Depends(get_db),
                      v: Vault = Depends(vault)) -> dict:
    """Emergency sign-in when Google is down (see break_glass.py). Every failure gives the same answer."""
    ip = request.client.host if request.client else ""
    try:
        user = break_glass.verify(db, v, body.username, body.password, body.code, ip)
    except break_glass.SignInFailed:
        raise HTTPException(401, "Sign-in failed. Check the username, password and code, or wait if the account "
                                 "is locked.") from None
    import time

    from platform_api.web_security import ensure_csrf
    request.session.clear()
    request.session.update({"uid": user.id, "iat": int(time.time()), "max_h": break_glass.SESSION_HOURS, "bg": True})
    ensure_csrf(request.session)
    return {"ok": True}


@router.post("/auth/logout")
def logout(request: Request) -> dict:
    request.session.clear()
    return {"ok": True}
