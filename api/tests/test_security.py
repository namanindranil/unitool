"""Security controls: CSRF, headers, AI-written files, sessions, rate limits, internal API."""
import time
from pathlib import Path

import pytest


def test_csrf_token_required_for_state_changes(client_for, app):
    c = client_for("csrf@unicommerce.com")
    token = c.cookies.get("us_csrf")
    assert token and len(token) > 30
    c.event_hooks["request"] = []                                   # behave like a forged cross-site request
    assert c.post("/api/skills/qna/request").status_code == 403
    assert c.post("/api/skills/qna/request", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert c.post("/api/skills/qna/request", headers={"X-CSRF-Token": token}).status_code == 200
    assert c.get("/api/me").status_code == 200                      # reads never need the token


def test_csrf_cookie_is_strict_and_not_httponly(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        r = c.post("/auth/dev-login", json={"email": "cookie@unicommerce.com"})
        cookie = [h for h in r.headers.get_list("set-cookie") if h.startswith("us_csrf=")][0]
        assert "SameSite=Strict" in cookie and "HttpOnly" not in cookie


def test_security_headers_on_api_and_app(client_for):
    c = client_for("headers@unicommerce.com")
    for path in ("/api/me", "/"):
        h = c.get(path).headers
        assert h["x-content-type-options"] == "nosniff"
        assert h["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in h["content-security-policy"]
        assert "script-src 'self'" in h["content-security-policy"]
        assert "strict-transport-security" not in h                 # http locally; set when BASE_URL is https


@pytest.mark.parametrize("name, inline, media", [
    ("report.md", True, "text/plain"),
    ("data.csv", True, "text/plain"),
    ("chart.png", True, "image/png"),
    ("page.html", False, "application/octet-stream"),
    ("logo.svg", False, "application/octet-stream"),
    ("doc.pdf", False, "application/octet-stream"),
    ("sheet.xlsx", False, "application/octet-stream"),
])
def test_ai_written_files_never_render_as_active_content(client_for, env, name, inline, media):
    from platform_api.db import Conversation, SessionLocal, User
    c = client_for("files@unicommerce.com")
    with SessionLocal() as db:
        uid = db.query(User).filter_by(email="files@unicommerce.com").one().id
        conv = Conversation(user_id=uid, skill_id="qna", title="files")
        db.add(conv)
        db.commit()
        cid = conv.id
    out = Path(env / "data" / "conversations" / cid / "out")
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text("<script>alert(document.cookie)</script>")
    r = c.get(f"/api/conversations/{cid}/files/{name}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith(media)
    assert r.headers["content-disposition"].startswith("inline" if inline else "attachment")
    assert r.headers["content-security-policy"].startswith("sandbox")
    assert r.headers["x-content-type-options"] == "nosniff"
    r = c.get(f"/api/conversations/{cid}/files/{name}?download=true")
    assert r.headers["content-disposition"].startswith("attachment")


def test_session_expires_after_fixed_hours(client_for, monkeypatch):
    """The sign-in time in the session sets a hard limit, even while the cookie itself is still valid."""
    from dataclasses import replace

    from platform_api import deps as rbac
    c = client_for("expiry@unicommerce.com")
    assert c.get("/api/me").status_code == 200
    one_hour = replace(rbac.get_settings(), session_hours=1)
    monkeypatch.setattr(rbac, "get_settings", lambda: one_hour)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 2 * 3600)   # cookie (12 h) still valid, session (1 h) not
    r = c.get("/api/me")
    assert r.status_code == 401 and "expired" in r.json()["detail"]
    monkeypatch.setattr(time, "time", real)
    assert c.get("/api/me").status_code == 401                      # the session was cleared, not just refused


def test_disabled_user_loses_access_immediately(client_for):
    admin = client_for("boss@unicommerce.com")
    c = client_for("leaver@unicommerce.com")
    uid = c.get("/api/me").json()["id"]
    assert admin.patch(f"/api/admin/users/{uid}", json={"disabled": True}).status_code == 200
    assert c.get("/api/me").status_code == 401


def test_rate_limit_returns_429_with_retry_after(client_for):
    from platform_api.main import LIMITER
    from platform_api.ratelimit import Rule
    c = client_for("busy@unicommerce.com")
    original = LIMITER.rules
    LIMITER.rules = (Rule("tiny", 3, 60, "user", frozenset(), ("/api/",)),)
    try:
        codes = [c.get("/api/me").status_code for _ in range(5)]
    finally:
        LIMITER.rules = original
    assert codes[:3] == [200, 200, 200] and codes[3:] == [429, 429]
    r = c.get("/api/me")   # rules restored; counters for the default rules are separate
    assert r.status_code == 200


def test_limiter_counts_per_user_and_per_ip():
    from platform_api.ratelimit import Limiter, MemoryCounter, Rule
    lim = Limiter(MemoryCounter(), (Rule("u", 2, 60, "user", frozenset({"POST"}), ("/api/",)),
                                    Rule("ip", 3, 60, "ip", frozenset(), ("/auth/",))))
    assert lim.check("POST", "/api/x", 1, "a") is None
    assert lim.check("POST", "/api/x", 1, "a") is None
    assert lim.check("POST", "/api/x", 1, "a")[0].name == "u"
    assert lim.check("POST", "/api/x", 2, "a") is None           # another user is unaffected
    assert lim.check("GET", "/api/x", 1, "a") is None            # rule covers POST only
    assert lim.check("POST", "/api/x", None, "a") is None        # per-user rule skips anonymous requests
    for _ in range(3):
        assert lim.check("GET", "/auth/login", None, "1.2.3.4") is None
    assert lim.check("GET", "/auth/login", None, "1.2.3.4")[0].name == "ip"
    assert lim.check("GET", "/auth/login", None, "5.6.7.8") is None


def test_redis_counter_shares_counts_and_survives_outage(monkeypatch):
    import fakeredis

    from platform_api import ratelimit
    server = fakeredis.FakeServer()
    monkeypatch.setattr("redis.Redis.from_url", lambda *a, **k: fakeredis.FakeRedis(server=server))
    a, b = ratelimit.RedisCounter("redis://x"), ratelimit.RedisCounter("redis://x")
    assert a.hit("k", 60) == 1 and b.hit("k", 60) == 2               # two API containers see one count
    assert a.ping()
    lim = ratelimit.Limiter(a, (ratelimit.Rule("r", 1, 60, "ip", frozenset(), ("/",)),))
    server.connected = False
    assert lim.check("GET", "/x", None, "ip") is None                  # Redis down: allow, do not error


def test_internal_api_needs_a_live_run_token(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        assert c.post("/internal/kb/search", json={"query": "x"}).status_code == 403
        assert c.post("/internal/kb/search", json={"query": "x"}, headers={"X-Run-Token": "nope"}).status_code == 403


def test_dev_login_is_off_outside_local_and_test(app, monkeypatch):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from platform_api.routers import auth
    prod_like = replace(auth.get_settings(), env="staging")
    monkeypatch.setattr(auth, "get_settings", lambda: prod_like)
    with TestClient(app) as c:
        assert c.post("/auth/dev-login", json={"email": "x@unicommerce.com"}).status_code == 404


def test_audit_rows_cannot_be_changed_on_postgres(app):
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from platform_api.db import Audit, SessionLocal
    with TestClient(app), SessionLocal() as db:
        if db.get_bind().dialect.name != "postgresql":
            pytest.skip("append-only audit is enforced by a Postgres trigger")
        db.add(Audit(action="test_append_only", target="x"))
        db.commit()
        with pytest.raises(Exception, match="append-only"):
            db.execute(text("UPDATE audit SET target = 'changed' WHERE action = 'test_append_only'"))
        db.rollback()
        with pytest.raises(Exception, match="append-only"):
            db.execute(text("DELETE FROM audit WHERE action = 'test_append_only'"))
        db.rollback()


def test_signed_in_users_behind_one_address_are_limited_per_user_not_per_address():
    from platform_api.ratelimit import DEFAULT_RULES, Limiter, MemoryCounter
    lim = Limiter(MemoryCounter(), DEFAULT_RULES)
    # 50 colleagues behind one office address, 20 reads each: nobody is refused
    assert all(lim.check("GET", "/api/me", uid, "10.0.0.1") is None for uid in range(50) for _ in range(20))
    # anonymous traffic from one address is still capped
    hits = [lim.check("GET", "/api/me", None, "203.0.113.9") for _ in range(301)]
    assert hits[-1] is not None and hits[-1][0].name == "anon-ip"
