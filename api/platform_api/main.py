"""Unitool API: assembles settings, logging, middleware and routers. Run: uvicorn platform_api.main:app."""
from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from platform_api import knowledge as kb
from platform_api import retention
from platform_api.config import get_settings
from platform_api.db import SessionLocal, init_db
from platform_api.metrics import MetricsMiddleware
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
    connectors_admin,
    conversations,
    health,
    internal,
    internal_builder,
    me,
    proposals,
    teams,
    web,
)
from platform_api.routers import tools as tools_router
from platform_api.security import Vault
from platform_api.services import tool_import
from platform_api.services.runs import DbRunQueue
from platform_api.services.tool_registry import ToolRegistry
from platform_api.web_security import CsrfMiddleware, SecurityHeadersMiddleware
from platform_api.worker import WorkerPool

S = get_settings()
S.validate()
configure_logging(S.log_level, S.log_format)
log = logging.getLogger("platform.api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    S.data_dir.mkdir(parents=True, exist_ok=True)
    # One request uses at most one database connection, so never run more request threads than the pool holds:
    # under load, requests then wait their turn instead of timing out waiting for a connection.
    import anyio.to_thread
    anyio.to_thread.current_default_thread_limiter().total_tokens = S.db_pool_size + S.db_max_overflow
    init_db(S.database_url, migrate=S.migrate_on_start, pool_size=S.db_pool_size, max_overflow=S.db_max_overflow)
    app.state.registry = ToolRegistry(S)
    with SessionLocal() as db:
        tool_import.prepare(db, S)                 # first start: tools/*.yaml become version 1
        tool_count = len(app.state.registry.get(db))
    app.state.repos = load_repos(S)
    app.state.vault = Vault.from_settings(S)
    app.state.queue = DbRunQueue(SessionLocal)
    with SessionLocal() as db:
        kb.ensure_index(db)
    pool = None
    if S.workers_in_api:
        pool = WorkerPool(S, app.state.registry, app.state.repos, app.state.vault, slots=S.workers,
                          wake=app.state.queue.wake)
        pool.start()
    stop_jobs = threading.Event()
    if S.retention_schedule:
        retention.start_daily(S, SessionLocal, stop_jobs)
    log.info("Unitool started", extra={"env": S.env, "tools": tool_count, "workers_in_api": bool(pool)})
    yield
    stop_jobs.set()
    if pool is not None:
        pool.stop(grace_s=10)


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
app.add_middleware(MetricsMiddleware)
app.add_middleware(RequestContextMiddleware)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    """Log the full error once, with the request ID, and give the user only the ID to quote."""
    # Starlette runs this handler outside RequestContextMiddleware, so read the ID it stored on the request.
    rid = getattr(request.state, "request_id", None) or request_id_var.get()
    log.error("unhandled error on %s %s", request.method, request.url.path, exc_info=exc, extra={"request_id": rid})
    return JSONResponse({"detail": "Something went wrong on our side. Quote this ID if you report it.",
                         "requestId": rid}, status_code=500, headers={"X-Request-ID": rid})


for module in (health, auth, me, conversations, proposals, connections, admin_users, teams, admin_reports,
               admin_tools, tools_router, connectors_admin, admin_knowledge, internal,
               internal_builder):
    app.include_router(module.router)
web.mount(app, S)          # last: its catch-all route serves the web app for every other path
