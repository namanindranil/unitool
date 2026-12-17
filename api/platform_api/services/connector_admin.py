"""Connectors: requests by team admins, inspection, review by super admins, and what runs receive.

| Kind    | Requested as                                  | Pinned by                                   |
|---------|-----------------------------------------------|---------------------------------------------|
| remote  | an https:// MCP URL (vendor or Unicommerce)   | the URL; reviewers check who runs it        |
| npm     | package + exact version                       | the registry's integrity hash, recorded     |
| pypi    | package + exact version                       | the registry's sha256 of its files, recorded |
| builtin | the platform's own (Kapture, Unitrail)        | the image                                   |
| host    | servers in this machine's ~/.claude.json      | the local pilot only                        |

1. A team admin requests a connector and says what it is for. Unitool checks the URL or looks the exact package
   version up in its registry and records its hash.
2. A super admin inspects it: Unitool starts it (packages in a locked-down container) and lists the tools it exposes.
3. The super admin approves it for chosen teams and ticks which tools are allowed. Tools the server marks read-only
   start ticked; everything else is off until ticked one by one. Or they reject it.
4. An approved connector is never edited. A new version is a new request with a new id.

Credentials: none, or one shared credential (an HTTP header for remote servers, an environment variable for
packages) stored encrypted by a super admin. Runs receive it only in their own config file.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import shutil
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from platform_api import connectors as builtin
from platform_api.config import Settings
from platform_api.db import Connector, ConnectorTeam, Team, ToolRow, ToolVersion, User, audit, now
from platform_api.presenters import iso
from platform_api.security import Vault

log = logging.getLogger("platform.connectors")

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,38}$")
RESERVED = {"platform", "atlassian", "builder", "claude", "unitool"}
EXACT_VERSION = re.compile(r"^\d+(\.\d+){1,3}([-.+][0-9A-Za-z.-]+)?$")
NPM_NAME = re.compile(r"^(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$")
PYPI_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
HEADER_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,79}$")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,79}$")
BLOCKED_HOSTS = ("localhost", ".local", ".localhost", ".internal")
KINDS = ("remote", "npm", "pypi")
INSPECT_TIMEOUT_S = 120


class InspectError(Exception):
    pass


# ---------- the platform's own connectors ----------

def seed_catalog(db: Session) -> int:
    """Record the platform's own connectors once, approved for the teams whose tools already use them."""
    if db.scalar(select(Connector).limit(1)) is not None:
        return 0
    rows = db.scalars(select(ToolRow)).all()
    seeded = 0
    for name, conn in builtin.CATALOG.items():
        used_by: set[int] = set()
        allowed: set[str] = set()
        for row in rows:
            v = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
            if v is None or name not in v.manifest.get("mcp_servers", []):
                continue
            used_by.add(row.owner_team_id)
            prefix = f"mcp__{name}__"
            allowed |= {t[len(prefix):] for t in v.manifest.get("mcp_tools", []) if t.startswith(prefix)}
        db.add(Connector(id=name, name=conn.label, purpose="Platform connector", kind="builtin" if conn.packaged
                         else "host", status="approved", allowed_tools=sorted(allowed),
                         discovered_tools=[{"name": t, "description": "", "readOnly": None, "destructive": None}
                                           for t in sorted(allowed)]))
        db.flush()
        for team_id in used_by:
            db.add(ConnectorTeam(connector_id=name, team_id=team_id))
        seeded += 1
    db.commit()
    return seeded


# ---------- requests ----------

def _check_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        raise HTTPException(400, "Remote connectors must use an https:// URL.")
    if parts.username or parts.password:
        raise HTTPException(400, "Put credentials in the connector's credential, not in the URL.")
    try:
        ipaddress.ip_address(host.strip("[]"))
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip or host == "localhost" or host.endswith(BLOCKED_HOSTS) or "." not in host:
        raise HTTPException(400, "Use the server's public host name, not an IP address or a local name.")
    return url


def registry_hash(kind: str, package: str, version: str) -> str:
    """The registry's hash for this exact version. Raises HTTPException when it does not exist."""
    try:
        if kind == "npm":
            r = httpx.get(f"https://registry.npmjs.org/{package}/{version}", timeout=15)
            if r.status_code == 404:
                raise HTTPException(400, f"npm has no {package}@{version}.")
            r.raise_for_status()
            integrity = (r.json().get("dist") or {}).get("integrity", "")
            if not integrity:
                raise HTTPException(400, f"npm has no integrity hash for {package}@{version}.")
            return str(integrity)
        r = httpx.get(f"https://pypi.org/pypi/{package}/{version}/json", timeout=15)
        if r.status_code == 404:
            raise HTTPException(400, f"PyPI has no {package}=={version}.")
        r.raise_for_status()
        files = r.json().get("urls") or []
        wheel = next((f for f in files if f.get("packagetype") == "bdist_wheel"), None) or (files[0] if files else None)
        if not wheel:
            raise HTTPException(400, f"PyPI has no files for {package}=={version}.")
        return f"sha256:{wheel['digests']['sha256']}"
    except httpx.HTTPError as exc:
        raise HTTPException(503, f"Could not reach the package registry: {type(exc).__name__}") from exc


def request(db: Session, actor: User, body: dict[str, Any]) -> dict[str, Any]:
    cid = str(body.get("id", "")).strip().lower()
    if not ID_RE.match(cid) or cid in RESERVED:
        raise HTTPException(400, "Give it a short id: lowercase letters, digits and dashes, starting with a letter.")
    if db.get(Connector, cid) is not None:
        raise HTTPException(409, "That id is taken. A new version of a connector needs a new id, such as linear-2.")
    kind = body.get("kind")
    if kind not in KINDS:
        raise HTTPException(400, "Kind must be remote, npm or pypi.")
    row = Connector(id=cid, name=str(body.get("name", "")).strip()[:80] or cid, purpose=str(body.get("purpose", ""))[:2000],
                    kind=kind, requested_by=actor.id, requested_for_team_id=actor.team_id)
    if not row.purpose.strip():
        raise HTTPException(400, "Say what the connector is for: reviewers approve it on that basis.")
    if kind == "remote":
        row.url = _check_url(str(body.get("url", "")))
    else:
        package, version = str(body.get("package", "")).strip(), str(body.get("version", "")).strip()
        if not (NPM_NAME if kind == "npm" else PYPI_NAME).match(package):
            raise HTTPException(400, "That is not a valid package name.")
        if not EXACT_VERSION.match(version):
            raise HTTPException(400, "Give an exact version, such as 1.4.2 (no ranges, tags or 'latest').")
        row.package, row.version, row.integrity = package, version, registry_hash(kind, package, version)
    ckind = body.get("credentialKind") or "none"
    cname = str(body.get("credentialName", "")).strip()
    if ckind not in ("none", "header", "env") or (ckind == "header" and kind != "remote") or \
            (ckind == "env" and kind == "remote"):
        raise HTTPException(400, "Remote connectors take a header credential; packages take an environment variable.")
    if ckind == "header" and not HEADER_NAME.match(cname) or ckind == "env" and not ENV_NAME.match(cname):
        raise HTTPException(400, "Give the header or environment variable name the connector expects.")
    row.credential_kind, row.credential_name = ckind, cname if ckind != "none" else ""
    db.add(row)
    audit(db, "connector_requested", user_id=actor.id, target=cid, outcome="pending", kind=kind,
          url=row.url, package=row.package, version=row.version)
    db.commit()
    return connector_out(db, row)


# ---------- inspection ----------

def _inspect_params(s: Settings, row: Connector, credential: str | None) -> Any:
    """What the MCP client connects to: the URL (with its header), or a locked-down container for a package."""
    from mcp.client.stdio import StdioServerParameters
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
    if row.kind == "remote":
        headers = {row.credential_name: credential} if credential and row.credential_kind == "header" else {}
        return streamable_http_client(row.url, http_client=create_mcp_http_client(headers=headers))
    docker = shutil.which("docker")
    if docker is None:
        raise InspectError("Inspecting a package needs Docker on this server.")
    image = s.inspect_node_image if row.kind == "npm" else s.inspect_uv_image
    env = ["-e", "HOME=/tmp", "-e", "npm_config_cache=/tmp/npm", "-e", "UV_CACHE_DIR=/tmp/uv",
           "-e", "UV_TOOL_DIR=/tmp/uvtools"]
    if credential and row.credential_kind == "env":
        env += ["-e", row.credential_name]                 # value passed through the environment, not the command
    args = ["run", "--rm", "-i", "--read-only", "--tmpfs", "/tmp:rw,size=512m",  # noqa: S108  # nosec B108 - in the container
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--memory", "768m", "--cpus", "1", "--pids-limit", "256",
            "--user", "1000:1000", *env, image]
    args += ["npx", "-y", f"{row.package}@{row.version}"] if row.kind == "npm" else \
        ["uvx", f"{row.package}=={row.version}"]
    proc_env = {row.credential_name: credential} if credential and row.credential_kind == "env" else {}
    proc_env |= {k: os.environ[k] for k in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG") if k in os.environ}
    return StdioServerParameters(command=docker, args=args, env=proc_env)


async def _list_tools(server: Any) -> list[dict[str, Any]]:
    from mcp.client.client import Client
    async with Client(server) as client:
        result = await client.list_tools()
    out = []
    for t in result.tools:
        ann = t.annotations
        out.append({"name": t.name, "description": (t.description or "")[:500],
                    "readOnly": getattr(ann, "read_only_hint", None) if ann else None,
                    "destructive": getattr(ann, "destructive_hint", None) if ann else None})
    return out


def list_tools_of(server: Any) -> list[dict[str, Any]]:
    """Start the server and list its tools (a seam the tests replace)."""
    return asyncio.run(asyncio.wait_for(_list_tools(server), INSPECT_TIMEOUT_S))


def inspect(db: Session, s: Settings, vault: Vault, actor: User, cid: str) -> dict[str, Any]:
    row = _reviewable(db, cid)
    credential = vault.open(row.credential_enc) if row.credential_enc else None
    try:
        tools = list_tools_of(_inspect_params(s, row, credential))
        row.discovered_tools, row.inspect_error = tools, ""
        if row.status == "requested":           # a starting point: read-only tools ticked, the rest off
            row.allowed_tools = sorted(t["name"] for t in tools if t.get("readOnly") is True)
    except Exception as exc:  # noqa: BLE001 - any failure to start or list is shown to the reviewer
        log.warning("inspecting connector %s failed: %s", cid, exc)
        row.inspect_error = (f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)[:500]
    row.inspected_at = row.updated_at = now()
    audit(db, "connector_inspected", user_id=actor.id, target=cid, outcome="error" if row.inspect_error else "ok",
          tools=len(row.discovered_tools or []))
    db.commit()
    return connector_out(db, row)


# ---------- review ----------

def _reviewable(db: Session, cid: str) -> Connector:
    row = db.get(Connector, cid)
    if row is None:
        raise HTTPException(404, "No such connector")
    return row


def approve(db: Session, actor: User, cid: str, team_ids: list[int], allowed: list[str], note: str) -> dict[str, Any]:
    row = _reviewable(db, cid)
    if row.status in ("rejected", "retired"):
        raise HTTPException(409, f"This connector is {row.status}. A new version needs a new request.")
    known = {t["name"] for t in row.discovered_tools or []}
    if row.kind in KINDS and not row.inspected_at:
        raise HTTPException(409, "Inspect it first, so you approve the tools it really exposes.")
    bad = set(allowed) - known
    if bad:
        raise HTTPException(400, f"Not tools of this connector: {sorted(bad)}")
    if not allowed:
        raise HTTPException(400, "Tick at least one tool.")
    teams = {t.id for t in db.scalars(select(Team).where(Team.id.in_(team_ids)))}
    if teams != set(team_ids):
        raise HTTPException(400, "Unknown team")
    before = (row.status, sorted(row.allowed_tools or []))
    row.status, row.allowed_tools, row.reviewed_by = "approved", sorted(set(allowed)), actor.id
    row.review_note, row.updated_at = note[:500], now()
    db.execute(delete(ConnectorTeam).where(ConnectorTeam.connector_id == cid))
    for tid in sorted(teams):
        db.add(ConnectorTeam(connector_id=cid, team_id=tid))
    writes = sorted(t["name"] for t in row.discovered_tools or [] if t["name"] in allowed and t.get("readOnly") is not True)
    audit(db, "connector_approved", user_id=actor.id, target=cid, outcome="ok", teams=sorted(teams),
          tools=row.allowed_tools, not_read_only=writes, before=before[0])
    db.commit()
    return connector_out(db, row)


def reject(db: Session, actor: User, cid: str, note: str) -> dict[str, Any]:
    row = _reviewable(db, cid)
    if row.kind not in KINDS:
        raise HTTPException(400, "Platform connectors cannot be rejected; retire them instead.")
    row.status, row.reviewed_by, row.review_note, row.updated_at = "rejected", actor.id, note[:500], now()
    db.execute(delete(ConnectorTeam).where(ConnectorTeam.connector_id == cid))
    audit(db, "connector_rejected", user_id=actor.id, target=cid, outcome="rejected", note=note[:300])
    db.commit()
    return connector_out(db, row)


def retire(db: Session, actor: User, cid: str) -> dict[str, Any]:
    """Stop every tool from using it (runs leave it out from the next message)."""
    row = _reviewable(db, cid)
    row.status, row.updated_at = "retired", now()
    db.execute(delete(ConnectorTeam).where(ConnectorTeam.connector_id == cid))
    audit(db, "connector_retired", user_id=actor.id, target=cid, outcome="ok")
    db.commit()
    return connector_out(db, row)


def set_credential(db: Session, vault: Vault, actor: User, cid: str, value: str | None) -> dict[str, Any]:
    row = _reviewable(db, cid)
    if row.credential_kind == "none":
        raise HTTPException(400, "This connector takes no credential.")
    value = (value or "").strip()
    row.credential_enc, row.credential_last4 = (vault.seal(value), value[-4:]) if value else (None, "")
    row.updated_at = now()
    audit(db, "connector_credential_set" if value else "connector_credential_cleared", user_id=actor.id,
          target=cid, outcome="ok")
    db.commit()
    return connector_out(db, row)


# ---------- reading ----------

def connector_out(db: Session, row: Connector, *, full: bool = True) -> dict[str, Any]:
    teams = [t for (t,) in db.execute(select(ConnectorTeam.team_id).where(ConnectorTeam.connector_id == row.id))]
    names = {t.id: t.name for t in db.scalars(select(Team).where(Team.id.in_(teams)))} if teams else {}
    requester = db.get(User, row.requested_by) if row.requested_by else None
    out = {"id": row.id, "name": row.name, "purpose": row.purpose, "kind": row.kind, "status": row.status,
           "url": row.url, "package": row.package, "version": row.version, "integrity": row.integrity,
           "credential": {"kind": row.credential_kind, "name": row.credential_name, "set": bool(row.credential_enc),
                          "last4": row.credential_last4},
           "allowedTools": list(row.allowed_tools or []),
           "teams": [{"id": t, "name": names.get(t, "?")} for t in teams],
           "requestedBy": {"id": requester.id, "name": requester.name, "email": requester.email} if requester else None,
           "createdAt": iso(row.created_at), "reviewNote": row.review_note}
    if full:
        out |= {"discoveredTools": list(row.discovered_tools or []), "inspectedAt": iso(row.inspected_at),
                "inspectError": row.inspect_error}
    return out


def visible(db: Session, actor: User) -> list[dict[str, Any]]:
    """Super admins: every connector. Team admins: those approved for their team, and their team's requests."""
    rows = db.scalars(select(Connector).order_by(Connector.status, Connector.name)).all()
    if actor.is_super_admin:
        return [connector_out(db, r) for r in rows]
    mine = set(approved_for_team(db, actor.team_id))
    return [connector_out(db, r, full=r.requested_for_team_id == actor.team_id) for r in rows
            if r.id in mine or r.requested_for_team_id == actor.team_id]


def approved_for_team(db: Session, team_id: int | None) -> dict[str, list[str]]:
    """Approved connectors a team's tools may use, with their allowed tool names."""
    if team_id is None:
        return {}
    rows = db.scalars(select(Connector).join(ConnectorTeam, ConnectorTeam.connector_id == Connector.id)
                      .where(ConnectorTeam.team_id == team_id, Connector.status == "approved")).all()
    return {r.id: list(r.allowed_tools or []) for r in rows}


def run_servers(db: Session, vault: Vault, names: tuple[str, ...]) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    """For a run: MCP configs of the requested remote and package connectors (with their credential), and every
    database connector's allowed tools. Connectors that are not approved are left out."""
    rows = {r.id: r for r in db.scalars(select(Connector).where(Connector.id.in_(names)))} if names else {}
    configs: dict[str, dict[str, Any]] = {}
    allowed: dict[str, set[str]] = {}
    for name, row in rows.items():
        allowed[name] = set(row.allowed_tools or []) if row.status == "approved" else set()
        if row.status != "approved" or row.kind not in KINDS:
            continue
        secret = vault.open(row.credential_enc) if row.credential_enc else ""
        if row.kind == "remote":
            cfg: dict[str, Any] = {"type": "http", "url": row.url}
            if secret and row.credential_kind == "header":
                cfg["headers"] = {row.credential_name: secret}
        else:
            cmd = ["npx", "-y", f"{row.package}@{row.version}"] if row.kind == "npm" else \
                ["uvx", f"{row.package}=={row.version}"]
            cfg = {"type": "stdio", "command": cmd[0], "args": cmd[1:],
                   "env": {row.credential_name: secret} if secret and row.credential_kind == "env" else {}}
        configs[name] = cfg
    return configs, allowed
