"""Browser-facing protections: security headers, CSRF tokens and safe serving of AI-written files.

Both middlewares are pure ASGI, so they cover every route, including ones added later, and nobody has to remember
to opt in.
"""
from __future__ import annotations

import hmac
import secrets
from collections.abc import Awaitable, Callable, MutableMapping
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

from starlette.responses import JSONResponse

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

CSRF_COOKIE = "us_csrf"
CSRF_HEADER = b"x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Unsafe requests that carry no session to protect: signing in, and calls from skill runs (authenticated by a
# per-run token in a header, which a browser on another site cannot set).
CSRF_EXEMPT_PREFIXES = ("/auth/dev-login", "/internal/")

APP_CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com data:",
    "img-src 'self' data: https://lh3.googleusercontent.com",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])
# For files the AI wrote: even if a browser decides to render one, nothing in it may run or load.
FILE_CSP = "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"


def _header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers", []):
        if key == name:
            return str(value.decode("latin-1"))
    return ""


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                defaults = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                    (b"content-security-policy", APP_CSP.encode()),
                ]
                if self.hsts:
                    defaults.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                headers += [(k, v) for k, v in defaults if k not in present]
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


class CsrfMiddleware:
    """Double-submit token. The session holds a random token; the browser gets it in a readable cookie and must
    echo it in the X-CSRF-Token header on every state-changing request. Another site can make the browser send the
    session cookie, but cannot read our cookie to copy it into the header.

    Must run inside SessionMiddleware (added before it), because it reads and writes scope["session"].
    """

    def __init__(self, app: ASGIApp, *, secure: bool) -> None:
        self.app = app
        self.secure = secure

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        session: dict[str, Any] = scope.get("session", {})
        method = scope.get("method", "GET")
        path = scope.get("path", "")
        if method not in SAFE_METHODS and not path.startswith(CSRF_EXEMPT_PREFIXES) and session.get("uid"):
            expected = str(session.get("csrf", ""))
            sent = _header(scope, CSRF_HEADER)
            if not expected or not hmac.compare_digest(expected, sent):
                response = JSONResponse({"detail": "Missing or invalid security token. Reload the page and try again."},
                                        status_code=403)
                await response(scope, receive, send)
                return
        cookie_value = _cookie(scope, CSRF_COOKIE)

        async def send_with_cookie(message: Message) -> None:
            if message["type"] == "http.response.start":
                token = ensure_csrf(session) if session.get("uid") else ""
                if token and token != cookie_value:
                    attrs = f"{CSRF_COOKIE}={token}; Path=/; SameSite=Strict" + ("; Secure" if self.secure else "")
                    message.setdefault("headers", []).append((b"set-cookie", attrs.encode()))
            await send(message)

        await self.app(scope, receive, send_with_cookie)


def ensure_csrf(session: dict[str, Any]) -> str:
    """Return the session's CSRF token, creating one if the session has none yet."""
    token = session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return str(token)


def _cookie(scope: Scope, name: str) -> str:
    raw = _header(scope, b"cookie")
    if not raw:
        return ""
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:  # noqa: BLE001 - a malformed cookie header just means "no cookie"
        return ""
    morsel = jar.get(name)
    return morsel.value if morsel else ""


# ---------- files written by the AI ----------

# Shown in the browser only as plain text or an image, never as HTML, SVG or script.
_INLINE_TYPES = {
    ".md": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/plain; charset=utf-8",
    ".json": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def file_response_headers(path: Path, download: bool) -> tuple[str, str, dict[str, str]]:
    """Media type, Content-Disposition type and extra headers for serving an AI-written file.

    Anything not on the allow-list (HTML, SVG, XML, scripts, Office files, unknown types) is always a download of
    application/octet-stream, so a planted page can never run in Unitool's origin.
    """
    suffix = path.suffix.lower()
    inline_type = _INLINE_TYPES.get(suffix)
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
               "Content-Security-Policy": FILE_CSP}
    if inline_type and not download:
        return inline_type, "inline", headers
    return "application/octet-stream", "attachment", headers
