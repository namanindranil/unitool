"""Kapture: each user connects their own login. Runs start the Kapture MCP server with that login only;
the credentials registered on the host machine are never passed to a run."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os


def server_config_for(username: str, password: str, source: str | None = None) -> dict:
    """MCP server config that logs in as this user. Host credentials are never used."""
    from platform_api.config import get_settings
    from platform_api.connectors import server_config
    return server_config("kapture", source or get_settings().connectors_source,
                         {"KAPTURE_USERNAME": username, "KAPTURE_PASSWORD": password})


async def _status(username: str, password: str) -> dict:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    cfg = server_config_for(username, password)
    keep = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "TMPDIR", "LANG") if k in os.environ}
    params = StdioServerParameters(command=cfg["command"], args=cfg.get("args", []), env={**keep, **cfg["env"]})
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        res = await session.call_tool("kapture_status", {})
        text = " ".join(getattr(c, "text", "") for c in getattr(res, "content", None) or [])
        return json.loads(text) if text.strip().startswith("{") else {"auth": {"ok": False, "error": text[:300]}}


def verify(username: str, password: str, timeout_s: int = 90) -> dict:
    """Log in through the Kapture MCP server. Returns {"name": ...} or raises ValueError with Kapture's reason."""
    try:
        status = asyncio.run(asyncio.wait_for(_status(username, password), timeout_s))
    except asyncio.TimeoutError as exc:
        raise ValueError("Kapture did not answer in time; try again") from exc
    auth = status.get("auth") or {}
    if auth.get("ok"):
        return {"name": auth.get("name") or username}
    reason = str(auth.get("error") or "login failed")
    with contextlib.suppress(ValueError, AttributeError):
        reason = json.loads(reason).get("reason", reason)
    raise ValueError(f"Kapture rejected that login: {reason[:200]}")
