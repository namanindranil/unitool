"""Break-glass sign-in: TOTP, one-time codes, lockout, generic errors, short sessions, alerts."""
import base64
import logging
import time
import uuid

import pytest


def test_totp_matches_rfc_6238_test_vectors():
    from platform_api.break_glass import totp
    secret = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
    # RFC 6238 appendix B (SHA-1), last 6 digits
    for t, expected in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")):
        assert totp(secret, t // 30) == expected


def test_code_window_and_format():
    from platform_api.break_glass import match_step, new_secret, totp
    s = new_secret()
    now = 1_800_000_000
    step = now // 30
    assert match_step(s, totp(s, step), at=now) == step
    assert match_step(s, totp(s, step - 1), at=now) == step - 1          # 30 s of clock drift is fine
    assert match_step(s, totp(s, step - 3), at=now) is None
    assert match_step(s, "12ab56", at=now) is None and match_step(s, "", at=now) is None


@pytest.fixture
def account(app):
    """A break-glass account created with the server command (password typed at the prompt)."""
    from fastapi.testclient import TestClient

    from platform_api import break_glass as bg
    with TestClient(app):
        pass
    username = f"emerg-{uuid.uuid4().hex[:6]}"
    password = "correct horse battery staple 42"
    secrets_shown = []
    import builtins
    orig_print = builtins.print
    prompts = iter([password, password])
    import getpass
    mp = pytest.MonkeyPatch()
    mp.setattr(getpass, "getpass", lambda *_a, **_k: next(prompts))
    mp.setattr(builtins, "print", lambda *a, **k: secrets_shown.append(" ".join(map(str, a))))
    try:
        assert bg.main(["create", "--username", username]) == 0
    finally:
        mp.undo()
        builtins.print = orig_print
    secret = next(line.split("key by hand: ")[1].strip() for line in secrets_shown if "key by hand" in line)
    return username, password, secret


def _code(secret, offset=0):
    from platform_api.break_glass import totp
    return totp(secret, int(time.time() // 30) + offset)


def test_sign_in_works_once_per_code_and_lasts_an_hour(app, account, caplog, monkeypatch):
    from fastapi.testclient import TestClient

    from platform_api import deps
    username, password, secret = account
    code = _code(secret)
    with TestClient(app) as c, caplog.at_level(logging.WARNING, logger="platform.security"):
        r = c.post("/auth/break-glass", json={"username": username, "password": password, "code": code})
        assert r.status_code == 200, r.text
        me = c.get("/api/me").json()
        assert me["role"] == "super_admin" and me["email"].endswith("@break-glass.local")
        assert me["breakGlassLastUse"]["username"] == username
        assert any("BREAK-GLASS SIGN-IN" in rec.getMessage() for rec in caplog.records)
        # an hour later the session is over, even though normal sessions last 12 hours
        real = time.time
        monkeypatch.setattr(deps.time, "time", lambda: real() + 3700)
        assert c.get("/api/me").status_code == 401
    with TestClient(app) as c2:                                   # the same code cannot be used again
        r = c2.post("/auth/break-glass", json={"username": username, "password": password, "code": code})
        assert r.status_code == 401


def test_every_failure_looks_the_same_and_five_lock_the_account(app, account):
    from fastapi.testclient import TestClient

    from platform_api.db import Audit, SessionLocal
    username, password, secret = account
    with TestClient(app) as c:
        answers = [
            c.post("/auth/break-glass", json={"username": "nobody-here", "password": password, "code": "123456"}),
            c.post("/auth/break-glass", json={"username": username, "password": "wrong password!!", "code": _code(secret)}),
            c.post("/auth/break-glass", json={"username": username, "password": password, "code": "000000"}),
        ]
        assert {a.status_code for a in answers} == {401} and len({a.text for a in answers}) == 1
        for _ in range(3):
            c.post("/auth/break-glass", json={"username": username, "password": "wrong password!!", "code": "000000"})
        # now locked: even the right password and code are refused
        r = c.post("/auth/break-glass", json={"username": username, "password": password, "code": _code(secret)})
        assert r.status_code == 401
    with SessionLocal() as db:
        reasons = [a.detail.get("reason", "") for a in db.query(Audit).filter_by(action="break_glass_sign_in",
                                                                                 target=username)]
    assert any("locked for 15 minutes" in r for r in reasons) and "locked" in reasons
    assert "unknown account" not in reasons                         # recorded against the typed name, not this one


def test_unlock_and_reset_commands(app, account):
    from platform_api import break_glass as bg
    from platform_api.db import BreakGlassAccount, SessionLocal
    username, _, _ = account
    with SessionLocal() as db:
        acct = db.query(BreakGlassAccount).filter_by(username=username).one()
        acct.failed_attempts, acct.locked_until = 4, bg.now()
        db.commit()
    assert bg.main(["unlock", "--username", username]) == 0
    with SessionLocal() as db:
        acct = db.query(BreakGlassAccount).filter_by(username=username).one()
        assert acct.failed_attempts == 0 and acct.locked_until is None
    assert bg.main(["create", "--username", username]) == 1               # already exists
    assert bg.main(["unlock", "--username", "bad name!"]) == 2


def test_break_glass_accounts_do_not_count_as_super_admins_for_the_floor(app, account):
    from platform_api.db import SessionLocal, User
    from platform_api.services.users import _active_super_admins
    with SessionLocal() as db:
        people = db.query(User).filter(User.role == "super_admin", User.disabled.is_(False),
                                       ~User.email.like("%@break-glass.local")).count()
        assert _active_super_admins(db) == people
