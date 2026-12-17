"""Rate limits per user and per client address.

Fixed one-minute windows. Redis holds the counters when REDIS_URL is set, so limits hold across every API
container; without Redis an in-process counter is used, which is only correct for a single server (local pilot
and tests).
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any, Protocol

from starlette.responses import JSONResponse

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

log = logging.getLogger("platform.ratelimit")


@dataclass(frozen=True)
class Rule:
    name: str
    limit: int                       # requests per window
    window_s: int
    by: str                          # "user" or "ip"
    methods: frozenset[str]          # empty: any method
    prefixes: tuple[str, ...]        # path prefixes the rule covers
    paths_end: tuple[str, ...] = ()  # optional suffixes, e.g. "/messages"
    anonymous_only: bool = False     # only requests without a signed-in user

    def matches(self, method: str, path: str) -> bool:
        if self.methods and method not in self.methods:
            return False
        if not path.startswith(self.prefixes):
            return False
        return not self.paths_end or path.endswith(self.paths_end)


DEFAULT_RULES: tuple[Rule, ...] = (
    # Sign-in requests from one address. Generous: a whole office signs in from one NAT address at 9 am, and Google
    # sign-in has no password to guess.
    Rule("auth", 120, 60, "ip", frozenset(), ("/auth/",)),
    # Starting runs costs money: new chats and new messages.
    Rule("runs", 10, 60, "user", frozenset({"POST"}), ("/api/conversations",), ("/api/conversations", "/messages")),
    # Everything else a signed-in user does.
    Rule("api-user", 600, 60, "user", frozenset(), ("/api/",)),
    # Requests without a session, per address. Signed-in users are limited per user instead: many people share one
    # office or VPN address, so an address limit on them would throttle everyone together.
    Rule("anon-ip", 300, 60, "ip", frozenset(), ("/api/", "/auth/"), anonymous_only=True),
)


class Counter(Protocol):
    uses_redis: bool

    def hit(self, key: str, window_s: int) -> int: ...
    def ping(self) -> bool: ...


class MemoryCounter:
    """Single-process counter. Correct only when one server handles all traffic."""

    uses_redis = False

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, tuple[int, float]] = {}

    def hit(self, key: str, window_s: int) -> int:
        now = time.time()
        with self._lock:
            count, expires = self._counts.get(key, (0, now + window_s))
            if now >= expires:
                count, expires = 0, now + window_s
            count += 1
            self._counts[key] = (count, expires)
            if len(self._counts) > 50_000:      # drop expired keys now and then
                self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
            return count

    def ping(self) -> bool:
        return True


class RedisCounter:
    uses_redis = True

    def __init__(self, url: str) -> None:
        import redis
        self._r = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    def hit(self, key: str, window_s: int) -> int:
        bucket = int(time.time() // window_s)
        k = f"rl:{key}:{bucket}"
        pipe = self._r.pipeline()
        pipe.incr(k)
        pipe.expire(k, window_s + 5)
        count, _ = pipe.execute()
        return int(count)

    def ping(self) -> bool:
        try:
            return bool(self._r.ping())
        except Exception:  # noqa: BLE001
            return False


class Limiter:
    def __init__(self, counter: Counter, rules: tuple[Rule, ...] = DEFAULT_RULES) -> None:
        self.counter = counter
        self.rules = rules

    @property
    def uses_redis(self) -> bool:
        return self.counter.uses_redis

    def ping(self) -> bool:
        return self.counter.ping()

    def check(self, method: str, path: str, user_id: int | None, ip: str) -> tuple[Rule, int] | None:
        """Count this request against every matching rule. Returns the first exceeded rule and seconds to wait."""
        for rule in self.rules:
            if not rule.matches(method, path):
                continue
            who = f"u{user_id}" if rule.by == "user" else f"ip{ip}"
            if rule.by == "user" and user_id is None:
                continue
            if rule.anonymous_only and user_id is not None:
                continue
            try:
                count = self.counter.hit(f"{rule.name}:{who}", rule.window_s)
            except Exception:  # noqa: BLE001 - never take the site down because Redis blipped
                log.warning("rate limit counter unavailable; allowing request", exc_info=True)
                return None
            if count > rule.limit:
                retry = rule.window_s - int(time.time()) % rule.window_s
                return rule, max(1, math.ceil(retry))
        return None


def make_limiter(redis_url: str) -> Limiter:
    return Limiter(RedisCounter(redis_url) if redis_url else MemoryCounter())


class RateLimitMiddleware:
    """Runs inside SessionMiddleware so it can count per signed-in user."""

    def __init__(self, app: ASGIApp, *, limiter: Limiter) -> None:
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        session = scope.get("session") or {}
        uid = session.get("uid")
        client = scope.get("client")
        ip = client[0] if client else "unknown"
        hit = self.limiter.check(scope.get("method", "GET"), scope.get("path", ""),
                                 int(uid) if uid is not None else None, ip)
        if hit is not None:
            rule, retry = hit
            log.warning("rate limited", extra={"rule": rule.name, "user_id": uid, "ip": ip})
            response = JSONResponse({"detail": "Too many requests. Wait a moment and try again.", "retryAfter": retry},
                                    status_code=429, headers={"Retry-After": str(retry)})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
