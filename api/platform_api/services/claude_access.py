"""Which Claude credential a run uses. There is no fallback: a tool runs on its own org key (set by its owners) or on
each user's own Claude login (a `claude setup-token` token), never on this server's login or a global setting.

| Tool's claude_mode | Credential passed to the run            | Missing means                               |
|--------------------|-----------------------------------------|---------------------------------------------|
| org_key            | ANTHROPIC_API_KEY = the tool's key      | refused: ask the tool's owners to set a key |
| user_login         | CLAUDE_CODE_OAUTH_TOKEN = user's token  | refused: connect Claude on Connections      |

Keys and tokens are stored sealed by the vault; only the last four characters are ever shown back.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from platform_api.db import ClaudeLogin, ToolRow, ToolSettingChange, User, audit, now
from platform_api.presenters import iso
from platform_api.security import Vault
from platform_api.tools import Tool

log = logging.getLogger("platform.claude")

ANTHROPIC_API = "https://api.anthropic.com"
ORG_KEY_PREFIX = "sk-ant-api"
USER_TOKEN_PREFIX = "sk-ant-oat"     # noqa: S105 - a prefix to check, not a secret
MODES = ("org_key", "user_login")
TOKEN_DAYS = 365            # `claude setup-token` tokens last a year; counted from when they were connected here
REMIND_DAYS = 30            # start reminding this long before
AUTH_FAILURE_HINTS = ("invalid api key", "authentication_error", "invalid bearer token", "oauth token",
                      "401", "please run /login", "not logged in")


class MissingCredential(Exception):
    """The run has no credential to use. The message is shown to the user."""


def expires_at(login: ClaudeLogin) -> datetime:
    connected = login.connected_at if login.connected_at.tzinfo else login.connected_at.replace(tzinfo=timezone.utc)
    return connected + timedelta(days=TOKEN_DAYS)


def missing_reason(db: Session, tool: Tool, user: User) -> str | None:
    """Why this user cannot run this tool now, or None. Cheap: nothing is decrypted."""
    if tool.claude_mode == "user_login":
        login = db.get(ClaudeLogin, user.id)
        if login is None:
            return (f"{tool.name} runs on your own Claude account. Connect Claude on the Connections page, "
                    "then send your message again.")
        if expires_at(login) <= now():
            return ("Your Claude token has expired (they last a year). Run `claude setup-token` and connect again on "
                    "the Connections page.")
        return None
    if not tool.has_key:
        return f"{tool.name} has no Claude key yet. Ask the {tool.owner_team or 'tool'} team's admins to set one."
    return None


def credential_for(db: Session, vault: Vault, tool: Tool, user: User) -> dict[str, str]:
    """The environment a run needs to reach Claude. Raises MissingCredential; never falls back."""
    reason = missing_reason(db, tool, user)
    if reason:
        raise MissingCredential(reason)
    if tool.claude_mode == "user_login":
        login = db.get(ClaudeLogin, user.id)
        assert login is not None
        return {"CLAUDE_CODE_OAUTH_TOKEN": vault.open(login.token_enc)}
    row = db.get(ToolRow, tool.id)
    if row is None or not row.claude_key_enc:
        raise MissingCredential(f"{tool.name} has no Claude key yet.")
    return {"ANTHROPIC_API_KEY": vault.open(row.claude_key_enc)}


def looks_like_auth_failure(error: str) -> bool:
    low = error.lower()
    return any(h in low for h in AUTH_FAILURE_HINTS)


def note_auth_failure(db: Session, tool: Tool, user: User, error: str) -> str:
    """Record a rejected credential and return what to tell the user."""
    if tool.claude_mode == "user_login":
        login = db.get(ClaudeLogin, user.id)
        if login is not None:
            login.last_error = "Claude rejected this login: " + error[:200]
        return "Claude rejected your login. Reconnect Claude on the Connections page with a fresh token."
    return f"Claude rejected {tool.name}'s key. Ask the {tool.owner_team or 'tool'} team's admins to replace it."


# ---------- a user's own Claude login ----------

def user_status(db: Session, user: User) -> dict[str, Any]:
    login = db.get(ClaudeLogin, user.id)
    if login is None:
        return {"connected": False, "last4": "", "connectedAt": None, "error": "", "expiresAt": None,
                "expiresSoon": False, "expired": False}
    ends = expires_at(login)
    return {"connected": True, "last4": login.token_last4, "connectedAt": iso(login.connected_at),
            "error": login.last_error, "expiresAt": iso(ends), "expired": ends <= now(),
            "expiresSoon": now() < ends <= now() + timedelta(days=REMIND_DAYS)}


def connect_user(db: Session, vault: Vault, user: User, token: str) -> dict[str, Any]:
    token = token.strip()
    if not token.startswith(USER_TOKEN_PREFIX) or len(token) < 40 or any(c.isspace() for c in token):
        raise HTTPException(400, "That is not a Claude login token. Run `claude setup-token` in a terminal and "
                                 "paste the token it prints (it starts with sk-ant-oat).")
    login = db.get(ClaudeLogin, user.id) or ClaudeLogin(user_id=user.id)
    login.token_enc, login.token_last4, login.connected_at, login.last_error = vault.seal(token), token[-4:], now(), ""
    db.merge(login)
    audit(db, "claude_connected", user_id=user.id, outcome="ok")
    db.commit()
    return user_status(db, user)


def disconnect_user(db: Session, user: User) -> dict[str, Any]:
    login = db.get(ClaudeLogin, user.id)
    if login is not None:
        db.delete(login)
        audit(db, "claude_disconnected", user_id=user.id, outcome="ok")
        db.commit()
    return user_status(db, user)


# ---------- a tool's org key ----------

def verify_org_key(key: str) -> None:
    """Ask Anthropic whether the key works (list models: free, no tokens spent). Raises ValueError or HTTPException."""
    try:
        r = httpx.get(f"{ANTHROPIC_API}/v1/models", headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                      timeout=15)
    except httpx.HTTPError as exc:
        raise HTTPException(503, f"Could not reach Anthropic to check the key: {type(exc).__name__}") from exc
    if r.status_code in (401, 403):
        raise ValueError("Anthropic rejected this key.")
    if r.status_code != 200:
        raise HTTPException(503, f"Could not check the key: Anthropic answered HTTP {r.status_code}.")


def set_tool_key(db: Session, vault: Vault, actor: User, tool: Tool, key: str) -> dict[str, Any]:
    key = key.strip()
    if not key.startswith(ORG_KEY_PREFIX) or len(key) < 40 or any(c.isspace() for c in key):
        raise HTTPException(400, "That is not an Anthropic API key (it starts with sk-ant-api).")
    try:
        verify_org_key(key)
    except ValueError as exc:
        audit(db, "tool_key_rejected", user_id=actor.id, skill_id=tool.id, target=tool.name, outcome="rejected")
        db.commit()
        raise HTTPException(400, str(exc)) from exc
    row = db.get(ToolRow, tool.id)
    if row is None:
        raise HTTPException(404, "Unknown tool")
    old = f"…{row.claude_key_last4}" if row.claude_key_enc else ""
    row.claude_key_enc, row.claude_key_last4 = vault.seal(key), key[-4:]
    row.claude_key_verified_at = row.updated_at = now()
    db.add(ToolSettingChange(tool_id=tool.id, field="claude_key", old_value=old, new_value=f"…{key[-4:]}",
                             user_id=actor.id))
    audit(db, "tool_key_set", user_id=actor.id, skill_id=tool.id, target=tool.name, outcome="ok")
    db.commit()
    return key_status(row)


def clear_tool_key(db: Session, actor: User, tool: Tool) -> dict[str, Any]:
    row = db.get(ToolRow, tool.id)
    if row is None:
        raise HTTPException(404, "Unknown tool")
    if row.claude_key_enc:
        db.add(ToolSettingChange(tool_id=tool.id, field="claude_key", old_value=f"…{row.claude_key_last4}",
                                 new_value="", user_id=actor.id))
        row.claude_key_enc, row.claude_key_last4, row.claude_key_verified_at = None, "", None
        row.updated_at = now()
        audit(db, "tool_key_cleared", user_id=actor.id, skill_id=tool.id, target=tool.name, outcome="ok")
        db.commit()
    return key_status(row)


def key_status(row: ToolRow) -> dict[str, Any]:
    return {"hasKey": bool(row.claude_key_enc), "last4": row.claude_key_last4 or "",
            "verifiedAt": iso(row.claude_key_verified_at)}
