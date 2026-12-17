"""Unitool API: assembles settings, logging, middleware and routers. Run: uvicorn platform_api.main:app."""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from starlette.middleware.sessions import SessionMiddleware

from platform_api import knowledge as kb
from platform_api import policy
from platform_api.config import get_settings
from platform_api.db import Run, RunEvent, SessionLocal, init_db, now
from platform_api.observability import RequestContextMiddleware, configure_logging, request_id_var
from platform_api.ratelimit import RateLimitMiddleware, make_limiter
from platform_api.repos import load_repos
from platform_api.routers import (
    admin_knowledge,
    admin_reports,
    admin_tools,
    admin_users,
    auth,
    connections,
    conversations,
    health,
    internal,
    me,
    proposals,
    web,
)
from platform_api.security import Vault
from platform_api.tools import load_tools
from platform_api.web_security import CsrfMiddleware, SecurityHeadersMiddleware
from platform_api.worker import Worker

S = get_settings()
S.validate()
configure_logging(S.log_level, S.log_format)
log = logging.getLogger("platform.api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    S.data_dir.mkdir(parents=True, exist_ok=True)
    init_db(S.database_url, migrate=S.migrate_on_start)
    app.state.skills = load_tools(S)
    policy.EVERYONE.clear()
    policy.EVERYONE.update(t.id for t in app.state.skills.values() if t.everyone)
    app.state.repos = load_repos(S)
    app.state.vault = Vault(S.enc_key)
    app.state.worker = Worker(S, app.state.skills, app.state.repos)
    app.state.worker.start()
    _recover_interrupted_runs()
    with SessionLocal() as db:
        kb.ensure_index(db)
    log.info("Unitool started", extra={"env": S.env, "tools": len(app.state.skills)})
    yield


def _recover_interrupted_runs() -> None:
    with SessionLocal() as db:
        for run in db.scalars(select(Run).where(Run.status.in_(["queued", "running"]))):
            run.status, run.error, run.finished_at = "failed", "the platform restarted during this run", now()
            db.add(RunEvent(run_id=run.id, conversation_id=run.conversation_id, kind="status",
                            payload={"status": "failed"}))
        db.commit()


app = FastAPI(title="Unitool", version="0.2.0", lifespan=lifespan,
              docs_url="/api/docs" if not S.is_deployed else None, redoc_url=None,
              openapi_url="/api/openapi.json" if not S.is_deployed else None)

_HTTPS = S.base_url.startswith("https://")
LIMITER = make_limiter(S.redis_url)
app.state.limiter = LIMITER
# Middleware runs outermost-last-added. From the outside in: request ID and access log, security headers, session
# cookie, rate limits (need the session to count per user), CSRF check (needs the session token).
app.add_middleware(CsrfMiddleware, secure=_HTTPS)
app.add_middleware(RateLimitMiddleware, limiter=LIMITER)
app.add_middleware(SessionMiddleware, secret_key=S.secret_key, session_cookie="us_session", same_site="lax",
                   https_only=_HTTPS, max_age=S.session_hours * 3600)
app.add_middleware(SecurityHeadersMiddleware, hsts=_HTTPS)
app.add_middleware(RequestContextMiddleware)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    """Log the full error once, with the request ID, and give the user only the ID to quote."""
    # Starlette runs this handler outside RequestContextMiddleware, so read the ID it stored on the request.
    rid = getattr(request.state, "request_id", None) or request_id_var.get()
    log.error("unhandled error on %s %s", request.method, request.url.path, exc_info=exc, extra={"request_id": rid})
    return JSONResponse({"detail": "Something went wrong on our side. Quote this ID if you report it.",
                         "requestId": rid}, status_code=500, headers={"X-Request-ID": rid})


for module in (health, auth, me, conversations, proposals, connections, admin_users, admin_reports, admin_tools,
               admin_knowledge, internal):
    app.include_router(module.router)
web.mount(app, S)          # last: its catch-all route serves the web app for every other path
