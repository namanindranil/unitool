"""Kapture: each user connects their own login. Runs start the Kapture MCP server with that login only;
the credentials registered on the host machine are never passed to a run."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

HOST_CRED_KEYS = ("KAPTURE_USERNAME", "KAPTURE_PASSWORD")


def server_entry() -> dict | None:
    """The kapture MCP server as registered in ~/.claude.json (command, args, env), or None."""
    claude_json = Path.home() / ".claude.json"
    if not claude_json.exists():
        return None
    entry = json.loads(claude_json.read_text()).get("mcpServers", {}).get("kapture")
    return dict(entry) if entry else None


def base_url() -> str:
    entry = server_entry() or {}
    return os.environ.get("KAPTURE_BASE_URL") or (entry.get("env") or {}).get("KAPTURE_BASE_URL", "")


def server_config_for(username: str, password: str) -> dict:
    """MCP server config that logs in as this user (host credentials stripped)."""
    entry = server_entry()
    if not entry:
        raise RuntimeError("the kapture MCP server is not registered in ~/.claude.json")
    env = {k: v for k, v in (entry.get("env") or {}).items() if k not in HOST_CRED_KEYS}
    env.update({"KAPTURE_USERNAME": username, "KAPTURE_PASSWORD": password})
    if base_url():
        env["KAPTURE_BASE_URL"] = base_url()
    cfg = {k: entry[k] for k in ("type", "command", "args") if k in entry}
    cfg["env"] = env
    return cfg


async def _status(username: str, password: str) -> dict:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    cfg = server_config_for(username, password)
    keep = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "TMPDIR", "LANG") if k in os.environ}
    params = StdioServerParameters(command=cfg["command"], args=cfg.get("args", []), env={**keep, **cfg["env"]})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.call_tool("kapture_status", {})
            text = " ".join(getattr(c, "text", "") for c in res.content)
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
    try:
        reason = json.loads(reason).get("reason", reason)
    except (ValueError, AttributeError):
        pass
    raise ValueError(f"Kapture rejected that login: {reason[:200]}")
