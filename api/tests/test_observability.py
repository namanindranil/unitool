import json
import logging

import pytest


def test_request_id_is_returned_and_honoured(client_for):
    c = client_for("obs@unicommerce.com")
    r = c.get("/api/me")
    assert len(r.headers["x-request-id"]) == 32
    r = c.get("/api/me", headers={"X-Request-ID": "trace-abc-123456"})
    assert r.headers["x-request-id"] == "trace-abc-123456"
    r = c.get("/api/me", headers={"X-Request-ID": "bad id with spaces"})   # not echoed: replaced with a fresh one
    assert r.headers["x-request-id"] != "bad id with spaces" and len(r.headers["x-request-id"]) == 32


def test_unhandled_error_returns_only_a_request_id(app, caplog):
    from fastapi.testclient import TestClient

    def boom():
        raise RuntimeError("secret internals")

    app.add_api_route("/api/_test_boom", boom)
    app.router.routes.insert(0, app.router.routes.pop())     # ahead of the web app's catch-all route
    try:
        with TestClient(app, raise_server_exceptions=False) as c, caplog.at_level(logging.ERROR):
            r = c.get("/api/_test_boom", headers={"X-Request-ID": "boom-req-0001"})
        assert r.status_code == 500
        assert r.json()["requestId"] == "boom-req-0001"
        assert "secret internals" not in r.text
        rec = [x for x in caplog.records if x.name == "platform.api"][-1]
        assert rec.request_id == "boom-req-0001" and rec.exc_info
    finally:
        app.router.routes = [rt for rt in app.router.routes if getattr(rt, "path", "") != "/api/_test_boom"]


def test_health_and_readiness(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        assert c.get("/healthz").json() == {"status": "ok"}
        r = c.get("/readyz")
        assert r.status_code == 200 and r.json()["checks"]["database"] == "ok"


def test_json_log_lines_carry_request_id_and_extras():
    from platform_api.observability import JsonFormatter, request_id_var
    token = request_id_var.set("req-json-0001")
    try:
        rec = logging.LogRecord("platform.x", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        rec.request_id = request_id_var.get()
        rec.status = 201
        line = json.loads(JsonFormatter().format(rec))
    finally:
        request_id_var.reset(token)
    assert line["msg"] == "hello world" and line["request_id"] == "req-json-0001" and line["status"] == 201
    assert line["level"] == "INFO" and line["ts"].endswith("Z")


@pytest.mark.parametrize("overrides, problem", [
    ({"env": "production", "dev_login": True}, "DEV_LOGIN must be off"),
    ({"env": "production", "base_url": "http://unitool.example"}, "BASE_URL must be https"),
    ({"env": "staging", "secret_key": "short"}, "SECRET_KEY must be at least 32"),
    ({"env": "production", "database_url": "sqlite:///x.db"}, "DATABASE_URL must point to Postgres"),
    ({"env": "production", "redis_url": ""}, "REDIS_URL is required"),
    ({"enc_key": "not-a-key"}, "ENC_KEY is not a valid key"),
    ({"env": "qa"}, "ENV must be one of"),
    ({"run_isolation": "none"}, "RUN_ISOLATION must not be none"),
    ({"kms_key_id": ""}, "KMS_KEY_ID is required"),
    ({"enc_key": "", "enc_keys": {}, "kms_key_id": "", "env": "local"}, "set KMS_KEY_ID .staging, production. or ENC_KEY"),
    ({"run_isolation": "vm"}, "RUN_ISOLATION must be none, config or container"),
    ({"connectors_source": "cloud"}, "CONNECTORS_SOURCE must be host or builtin"),
    ({"launcher": "unix:///run/l.sock", "launcher_token": "short"}, "LAUNCHER_TOKEN of at least 32"),
    ({"launcher": "tcp://x"}, "LAUNCHER must be docker or unix"),
])
def test_unsafe_settings_refuse_to_start(env, overrides, problem):
    from dataclasses import replace

    from platform_api.config import ConfigError, get_settings
    safe = replace(get_settings(), env="production", dev_login=False, base_url="https://unitool.example",
                   secret_key="x" * 40, database_url="postgresql+psycopg://u@h/db", redis_url="redis://r:6379/0",
                   google_client_id="id", google_client_secret="secret", run_isolation="config",
                   kms_key_id="alias/unitool")
    safe.validate()
    with pytest.raises(ConfigError, match=problem):
        replace(safe, **overrides).validate()


def test_metrics_are_protected_and_report_routes_and_queue(client_for, app, monkeypatch):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from platform_api.routers import health
    c = client_for("metrics@unicommerce.com")
    c.get("/api/me")
    c.get("/api/conversations/does-not-exist")
    r = c.get("/metrics")                                   # local, no token: this machine only
    assert r.status_code == 200
    text = r.text
    assert 'unitool_http_requests_total{method="GET",route="/api/me",status="200"}' in text
    assert 'route="/api/conversations/{cid}"' in text and "does-not-exist" not in text   # templates, never ids
    assert 'unitool_runs{state="queued"}' in text and "unitool_database_up 1.0" in text
    prod = replace(health.get_settings(), metrics_token="m" * 32, env="production")
    monkeypatch.setattr(health, "get_settings", lambda: prod)
    with TestClient(app) as anon:
        assert anon.get("/metrics").status_code == 404
        assert anon.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
        assert anon.get("/metrics", headers={"Authorization": "Bearer " + "m" * 32}).status_code == 200
