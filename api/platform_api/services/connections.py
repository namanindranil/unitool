"""Per-user connections (Jira, Kapture) and the status of shared connections and code repositories."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from platform_api import jira as jira_api
from platform_api import kapture as kapture_api
from platform_api.config import Settings
from platform_api.db import JiraCredential, KaptureCredential, User, audit, now
from platform_api.repos import Repo
from platform_api.repos import status as repo_status
from platform_api.security import Vault
from platform_api.tools import Tool


def me_connections(db: Session, user: User) -> dict[str, Any]:
    cred = db.get(JiraCredential, user.id)
    kc = db.get(KaptureCredential, user.id)
    from platform_api.services.claude_access import user_status
    return {"claude": user_status(db, user),
            "jira": {"connected": bool(cred), "displayName": cred.display_name if cred else "",
                     "email": cred.email if cred else ""},
            "kapture": {"connected": bool(kc), "username": kc.username if kc else "",
                        "displayName": kc.display_name if kc else ""}}


def connect_jira(db: Session, s: Settings, vault: Vault, user: User, email: str, token: str) -> dict[str, Any]:
    email, token = email.strip(), token.strip()
    try:
        me_ = jira_api.verify(s.jira_site, email, token, s.jira_cloud_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    cred = db.get(JiraCredential, user.id) or JiraCredential(user_id=user.id)
    cred.email, cred.token_enc = email, vault.seal(token)
    cred.account_id, cred.display_name, cred.verified_at = me_["accountId"], me_["displayName"], now()
    cred.api_base = me_.get("base", "")
    db.merge(cred)
    audit(db, "jira_connected", user_id=user.id, target=me_["displayName"], outcome="ok")
    db.commit()
    return {"connected": True, "displayName": me_["displayName"], "email": cred.email}


def disconnect_jira(db: Session, user: User) -> dict[str, Any]:
    cred = db.get(JiraCredential, user.id)
    if cred:
        db.delete(cred)
        audit(db, "jira_disconnected", user_id=user.id, outcome="ok")
        db.commit()
    return {"connected": False}


def connect_kapture(db: Session, vault: Vault, user: User, username: str, password: str) -> dict[str, Any]:
    username = username.strip()
    try:
        me_ = kapture_api.verify(username, password)
    except ValueError as exc:
        audit(db, "kapture_connect_failed", user_id=user.id, target=username[:200], outcome="rejected")
        db.commit()
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - server not registered, npx missing, network
        raise HTTPException(503, f"Could not reach Kapture: {str(exc)[:200]}") from exc
    kc = db.get(KaptureCredential, user.id) or KaptureCredential(user_id=user.id)
    kc.username, kc.password_enc = username, vault.seal(password)
    kc.display_name, kc.verified_at = me_["name"], now()
    db.merge(kc)
    audit(db, "kapture_connected", user_id=user.id, target=me_["name"], outcome="ok")
    db.commit()
    return {"connected": True, "username": kc.username, "displayName": kc.display_name}


def disconnect_kapture(db: Session, user: User) -> dict[str, Any]:
    kc = db.get(KaptureCredential, user.id)
    if kc:
        db.delete(kc)
        audit(db, "kapture_disconnected", user_id=user.id, outcome="ok")
        db.commit()
    return {"connected": False}


SHARED_LABELS = {"mysql-agent": ("MySQL replicas", "mysql-agent via SSH bastion; SELECT only, catalog servers only"),
                 "unitrail": ("Unitrail logs", "Grafana Loki; tenant required")}


def shared_status(tools: dict[str, Tool], repos: dict[str, Repo]) -> dict[str, Any]:
    claude_json = Path.home() / ".claude.json"
    registered = set(json.loads(claude_json.read_text()).get("mcpServers", {})) if claude_json.exists() else set()
    used_by: dict[str, list[str]] = {}
    for t in tools.values():
        for srv in t.mcp_servers:
            used_by.setdefault(srv, []).append(t.name)
        if t.atlassian_read:
            used_by.setdefault("atlassian", []).append(t.name)
        for r in t.repos:
            used_by.setdefault("repo:" + r, []).append(t.name)
    shared = [{"id": "atlassian", "name": "Jira and Confluence (read)", "detail": "Atlassian connector of the platform owner"
               " (pilot); a read-only service account in production", "ok": True, "usedBy": used_by.get("atlassian", [])}]
    for srv, (name, detail) in SHARED_LABELS.items():
        if srv in used_by:
            shared.append({"id": srv, "name": name, "detail": detail, "ok": srv in registered, "usedBy": used_by[srv]})
    repo_rows = [{**repo_status(r), "usedBy": used_by.get("repo:" + r.name, [])} for r in repos.values()]
    return {"shared": shared, "repos": repo_rows}
