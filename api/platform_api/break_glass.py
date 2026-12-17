"""Break-glass sign-in: a way in for super admins when Google sign-in is down.

- Accounts are created only with this command on the server, never through the app:

      cd api && .venv/bin/python -m platform_api.break_glass create --username ops-emergency
      cd api && .venv/bin/python -m platform_api.break_glass reset-password --username ops-emergency
      cd api && .venv/bin/python -m platform_api.break_glass reset-code --username ops-emergency
      cd api && .venv/bin/python -m platform_api.break_glass unlock --username ops-emergency
      cd api && .venv/bin/python -m platform_api.break_glass list

- Signing in needs the password (argon2id hash stored) and a fresh code from an authenticator app (TOTP, RFC 6238;
  each code works once). Five wrong attempts lock the account for 15 minutes.
- The page is at /break-glass and is not linked from anywhere. The session lasts one hour.
- Every attempt is audited; every successful sign-in is logged at WARNING on the "platform.security" logger (alarm
  on it) and shown to super admins in the app. Rotate the password after each use.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import logging
import secrets
import struct
import sys
import time
from datetime import timedelta
from urllib.parse import quote

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from platform_api.db import BreakGlassAccount, User, audit, now

BREAK_GLASS_DOMAIN = "break-glass.local"     # cannot be signed in through Google (domain check)
MAX_ATTEMPTS = 5
LOCK_MINUTES = 15
SESSION_HOURS = 1
MIN_PASSWORD = 20
STEP_S = 30
DIGITS = 6

log = logging.getLogger("platform.security")
_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))      # keeps timing the same for unknown usernames


class SignInFailed(Exception):
    """Generic failure: the caller never learns which part was wrong."""


# ---------- TOTP (RFC 6238, SHA-1, 30 s, 6 digits: what authenticator apps expect) ----------

def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS
    return str(code).zfill(DIGITS)


def match_step(secret: str, code: str, at: float | None = None, window: int = 1) -> int | None:
    """The time step the code belongs to (allowing one step of clock drift either way), or None."""
    code = code.strip().replace(" ", "")
    if not (code.isdigit() and len(code) == DIGITS):
        return None
    current = int((at if at is not None else time.time()) // STEP_S)
    for step in range(current - window, current + window + 1):
        if hmac.compare_digest(totp(secret, step), code):
            return step
    return None


def provisioning_uri(username: str, secret: str, issuer: str = "Unitool") -> str:
    return (f"otpauth://totp/{quote(issuer)}:{quote(username)}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_S}")


# ---------- sign-in ----------

def verify(db: Session, vault, username: str, password: str, code: str, ip: str) -> User:
    """Check a break-glass sign-in. Raises SignInFailed for every kind of failure, with the reason only audited."""
    acct = db.scalar(select(BreakGlassAccount).where(BreakGlassAccount.username == username.strip().lower()))
    if acct is None:
        _check_password(_DUMMY_HASH, password)
        audit(db, "break_glass_sign_in", target=username[:60], outcome="denied", reason="unknown account", ip=ip)
        db.commit()
        raise SignInFailed
    locked = acct.locked_until
    if locked is not None:
        locked = locked if locked.tzinfo else locked.replace(tzinfo=now().tzinfo)
    if locked is not None and locked > now():
        audit(db, "break_glass_sign_in", target=acct.username, outcome="denied", reason="locked", ip=ip)
        db.commit()
        raise SignInFailed
    reason = ""
    step = None
    if not _check_password(acct.password_hash, password):
        reason = "wrong password"
    else:
        step = match_step(vault.open(acct.totp_secret_enc), code)
        if step is None:
            reason = "wrong code"
        elif step <= acct.last_totp_step:
            reason = "code already used"
    user = db.get(User, acct.user_id)
    if not reason and (user is None or user.disabled):
        reason = "account disabled"
    if reason:
        acct.failed_attempts += 1
        if acct.failed_attempts >= MAX_ATTEMPTS:
            acct.locked_until = now() + timedelta(minutes=LOCK_MINUTES)
            acct.failed_attempts = 0
            reason += f"; locked for {LOCK_MINUTES} minutes"
        audit(db, "break_glass_sign_in", target=acct.username, outcome="denied", reason=reason, ip=ip)
        db.commit()
        raise SignInFailed
    assert step is not None and user is not None
    acct.failed_attempts, acct.locked_until, acct.last_totp_step, acct.last_used_at = 0, None, step, now()
    audit(db, "break_glass_sign_in", user_id=user.id, target=acct.username, outcome="ok", ip=ip)
    db.commit()
    log.warning("BREAK-GLASS SIGN-IN by %s from %s: rotate its password after this session", acct.username, ip,
                extra={"alert": "break_glass_sign_in", "account": acct.username, "ip": ip})
    return user


def _check_password(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


def last_use(db: Session) -> dict | None:
    """The most recent break-glass sign-in in the last 7 days, for the super admins' banner."""
    row = db.scalar(select(BreakGlassAccount).where(BreakGlassAccount.last_used_at >= now() - timedelta(days=7))
                    .order_by(BreakGlassAccount.last_used_at.desc()))
    if row is None:
        return None
    from platform_api.presenters import iso
    return {"username": row.username, "at": iso(row.last_used_at)}


# ---------- server command ----------

def _ask_password() -> str:
    while True:
        first = getpass.getpass(f"New password (at least {MIN_PASSWORD} characters): ")
        if len(first) < MIN_PASSWORD:
            print(f"Too short: use at least {MIN_PASSWORD} characters (a passphrase from the password vault).")
            continue
        if getpass.getpass("Again: ") != first:
            print("They do not match.")
            continue
        return first


def _show_secret(username: str, secret: str) -> None:
    print("\nAdd this to the authenticator app (it is shown once):")
    print(f"  {provisioning_uri(username, secret)}")
    print(f"  or the key by hand: {secret}\n")


def main(argv: list[str] | None = None) -> int:
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal, init_db
    from platform_api.security import Vault
    from platform_api.services.teams import unassigned_team

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["create", "reset-password", "reset-code", "unlock", "list"])
    ap.add_argument("--username", default="")
    args = ap.parse_args(argv)
    s = get_settings()
    init_db(s.database_url, migrate=s.migrate_on_start)
    vault = Vault.from_settings(s)
    with SessionLocal() as db:
        if args.action == "list":
            for a in db.scalars(select(BreakGlassAccount).order_by(BreakGlassAccount.username)):
                print(f"{a.username}  last used {a.last_used_at or 'never'}  locked until {a.locked_until or '-'}")
            return 0
        username = args.username.strip().lower()
        if not username or not username.replace("-", "").replace("_", "").isalnum() or len(username) > 40:
            print("Give --username: letters, digits, - and _ only, up to 40 characters.", file=sys.stderr)
            return 2
        acct = db.scalar(select(BreakGlassAccount).where(BreakGlassAccount.username == username))
        if args.action == "create":
            if acct is not None:
                print("That account exists. Use reset-password or reset-code.", file=sys.stderr)
                return 1
            password, secret = _ask_password(), new_secret()
            user = User(email=f"{username}@{BREAK_GLASS_DOMAIN}", name=f"Break-glass ({username})",
                        role="super_admin", team_id=unassigned_team(db).id)
            db.add(user)
            db.flush()
            db.add(BreakGlassAccount(username=username, password_hash=_hasher.hash(password),
                                     totp_secret_enc=vault.seal(secret), user_id=user.id))
            audit(db, "break_glass_account_created", target=username, outcome="ok")
            db.commit()
            _show_secret(username, secret)
            print("Created. Sign in at <BASE_URL>/break-glass. Store the password in the team password vault.")
            return 0
        if acct is None:
            print("No such account.", file=sys.stderr)
            return 1
        if args.action == "reset-password":
            acct.password_hash = _hasher.hash(_ask_password())
            acct.failed_attempts, acct.locked_until = 0, None
        elif args.action == "reset-code":
            secret = new_secret()
            acct.totp_secret_enc, acct.last_totp_step = vault.seal(secret), 0
            _show_secret(username, secret)
        elif args.action == "unlock":
            acct.failed_attempts, acct.locked_until = 0, None
        audit(db, f"break_glass_{args.action.replace('-', '_')}", target=username, outcome="ok")
        db.commit()
        print("Done.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
