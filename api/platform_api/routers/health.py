"""Liveness and readiness probes for the load balancer and container orchestrator."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from platform_api.db import SessionLocal

router = APIRouter(include_in_schema=False)
log = logging.getLogger("platform.health")


@router.get("/healthz")
def healthz() -> dict:
    """The process is up. Never touches dependencies, so a database outage does not restart every container."""
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request) -> JSONResponse:
    """Ready to take traffic: the database answers and, when configured, Redis answers."""
    checks: dict[str, str] = {}
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001
        log.exception("readiness: database check failed")
        checks["database"] = "failed"
    limiter = getattr(request.app.state, "limiter", None)
    if limiter is not None and getattr(limiter, "uses_redis", False):
        checks["redis"] = "ok" if limiter.ping() else "failed"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if ok else "unavailable", "checks": checks}, status_code=200 if ok else 503)
