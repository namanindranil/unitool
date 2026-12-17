"""Connectors (MCP servers) runs may use, and how to start each one.

Two sources:
- "builtin": the connector programs baked into Unitool's images at pinned versions, configured from the platform's
  own environment (secrets in staging and production). The only source for container runs.
- "host": the MCP servers registered in this machine's ~/.claude.json. The local pilot's source, and the only one
  for connectors that are not packaged yet (mysql-agent).

A connector's shared settings come only from an explicit allow-list of environment variables, so a run never sees
any other platform secret. Per-user credentials (Kapture) are added by the caller for that user only.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Connector:
    name: str
    label: str
    command: tuple[str, ...] = ()            # builtin command (on PATH in the images); empty: not packaged
    shared_env: tuple[str, ...] = ()         # platform environment variables this connector may receive
    per_user_env: tuple[str, ...] = ()       # set from the signed-in user's own connection, never from the host
    host_only_env: tuple[str, ...] = field(default=())   # host entries' variables never passed through

    @property
    def packaged(self) -> bool:
        return bool(self.command)


CATALOG: dict[str, Connector] = {
    "kapture": Connector("kapture", "Kapture", ("kapture-crm-mcp",), shared_env=("KAPTURE_BASE_URL",),
                         per_user_env=("KAPTURE_USERNAME", "KAPTURE_PASSWORD")),
    "unitrail": Connector("unitrail", "Unitrail logs", ("unitrail-mcp",),
                          shared_env=("UNITRAIL_URL", "UNITRAIL_USERNAME", "UNITRAIL_PASSWORD")),
    # A local build on the pilot machine; packaged with the connector catalog (phase 3).
    "mysql-agent": Connector("mysql-agent", "MySQL replicas"),
    "kibana": Connector("kibana", "Kibana"),
}


class ConnectorError(RuntimeError):
    pass


def host_entries() -> dict[str, Any]:
    claude_json = Path.home() / ".claude.json"
    if not claude_json.exists():
        return {}
    servers = json.loads(claude_json.read_text()).get("mcpServers", {})
    return servers if isinstance(servers, dict) else {}


def packaged(names: tuple[str, ...] | list[str], remote: tuple[str, ...] | set[str] = ()) -> bool:
    """True when every named connector can run in a container: it ships in the images, or it is a remote server
    reached over HTTPS."""
    return all(n in remote or (n in CATALOG and CATALOG[n].packaged) for n in names)


def server_config(name: str, source: str, user_env: dict[str, str] | None = None) -> dict[str, Any]:
    """MCP server config (command, args, env) for one connector."""
    conn = CATALOG.get(name)
    user_env = {k: v for k, v in (user_env or {}).items() if conn and k in conn.per_user_env}
    if source == "builtin":
        if conn is None or not conn.packaged:
            raise ConnectorError(f"the {name} connector is not packaged in the run image yet")
        env = {k: os.environ[k] for k in conn.shared_env if os.environ.get(k)}
        env.update(user_env)
        return {"type": "stdio", "command": conn.command[0], "args": list(conn.command[1:]), "env": env}
    entry = host_entries().get(name)
    if not entry:
        raise ConnectorError(f"MCP server {name!r} is not registered in ~/.claude.json")
    cfg = {k: entry[k] for k in ("type", "command", "args", "url") if k in entry}
    env = dict(entry.get("env") or {})
    if conn is not None:
        for k in conn.per_user_env:          # host credentials are never used for per-user connectors
            env.pop(k, None)
        for k in conn.shared_env:            # platform settings override the host file when set
            if os.environ.get(k):
                env[k] = os.environ[k]
    env.update(user_env)
    cfg["env"] = env
    return cfg
