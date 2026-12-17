"""Prometheus metrics at GET /metrics.

Two kinds:
- request metrics counted in this API process (requests by route and status, latency);
- platform metrics read from the database when scraped (queue depth and age, running turns, turn outcomes, duration
  and cost over the last 15 minutes), so they are correct whichever API or worker process did the work.

/metrics is not public: it needs METRICS_TOKEN as a bearer token, or (locally, with no token set) a request from this
machine.
"""
from __future__ import annotations

import hmac
import time
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from datetime import timedelta
from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily, Metric
from sqlalchemy import func, select

from platform_api.db import Run, SessionLocal, now

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

REGISTRY = CollectorRegistry(auto_describe=True)
HTTP_REQUESTS = Counter("unitool_http_requests_total", "HTTP requests", ["method", "route", "status"],
                        registry=REGISTRY)
HTTP_LATENCY = Histogram("unitool_http_request_seconds", "HTTP request latency", ["method", "route"],
                         buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10), registry=REGISTRY)
WINDOW = timedelta(minutes=15)


class PlatformCollector:
    """Run and queue figures from the database, computed at scrape time."""

    def collect(self) -> Iterable[Metric]:
        try:
            with SessionLocal() as db:
                counts: dict[str, int] = {status: n for status, n in db.execute(
                    select(Run.status, func.count()).where(Run.status.in_(["queued", "running"]))
                    .group_by(Run.status)).all()}
                oldest = db.scalar(select(func.min(Run.created_at)).where(Run.status == "queued"))
                since = now() - WINDOW
                recent = db.execute(select(Run.skill_id, Run.status, func.count(), func.sum(Run.cost_usd),
                                           func.avg(Run.duration_ms)).where(Run.finished_at >= since)
                                    .group_by(Run.skill_id, Run.status)).all()
        except Exception:  # noqa: BLE001 - a scrape must not fail because the database blipped
            up = GaugeMetricFamily("unitool_database_up", "Database reachable from this API process")
            up.add_metric([], 0)
            yield up
            return
        up = GaugeMetricFamily("unitool_database_up", "Database reachable from this API process")
        up.add_metric([], 1)
        yield up
        queue = GaugeMetricFamily("unitool_runs", "Turns by state", labels=["state"])
        for state in ("queued", "running"):
            queue.add_metric([state], counts.get(state, 0))
        yield queue
        age = GaugeMetricFamily("unitool_queue_oldest_seconds", "Age of the oldest queued turn (0 if none)")
        if oldest is not None:
            oldest = oldest if oldest.tzinfo else oldest.replace(tzinfo=now().tzinfo)
        age.add_metric([], (now() - oldest).total_seconds() if oldest else 0.0)
        yield age
        finished = GaugeMetricFamily("unitool_runs_finished_15m", "Turns finished in the last 15 minutes",
                                     labels=["tool", "status"])
        cost = GaugeMetricFamily("unitool_cost_usd_15m", "Estimated cost of turns finished in the last 15 minutes",
                                 labels=["tool"])
        duration = GaugeMetricFamily("unitool_run_avg_seconds_15m", "Average turn duration, last 15 minutes",
                                     labels=["tool", "status"])
        cost_by_tool: dict[str, float] = {}
        for tool, status, n, total_cost, avg_ms in recent:
            finished.add_metric([tool, status], n)
            duration.add_metric([tool, status], float(avg_ms or 0) / 1000)
            cost_by_tool[tool] = cost_by_tool.get(tool, 0.0) + float(total_cost or 0)
        for tool, c in cost_by_tool.items():
            cost.add_metric([tool], c)
        yield finished
        yield cost
        yield duration


REGISTRY.register(PlatformCollector())


def render() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


def allowed(authorization: str, client_host: str, token: str, deployed: bool) -> bool:
    if token:
        return hmac.compare_digest(authorization, f"Bearer {token}")
    return not deployed and client_host in ("127.0.0.1", "::1", "localhost", "testclient")


class MetricsMiddleware:
    """Counts every request by route template (never the raw path, which would hold ids)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in ("/metrics", "/healthz"):
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            route = scope.get("route")
            template = getattr(route, "path", None) or ("/assets" if scope.get("path", "").startswith("/assets/")
                                                        else "other")
            method = scope.get("method", "")
            HTTP_REQUESTS.labels(method, template, str(status)).inc()
            HTTP_LATENCY.labels(method, template).observe(time.perf_counter() - started)
