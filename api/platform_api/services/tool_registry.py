"""Tools as the API and workers use them, built from the database.

Each published tool runs its current version. A version's skill files are written once to a read-only folder
(DATA_DIR/tool-files/<tool>/v<number>/) the first time it is used, so the runner reads them like any other files,
and a version never changes after it is published. A draft being tested is written to a folder named after a hash
of its content (draft-<hash>), so every saved change gets a fresh folder.

The registry is cached per process and rebuilt when any tool changes (one cheap query per call).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platform_api import policy
from platform_api.config import Settings
from platform_api.db import ToolRow, ToolVersion
from platform_api.tools import SkillRef, Tool, oncall_access

log = logging.getLogger("platform.tools")


def files_dir(s: Settings, tool_id: str, number: int) -> Path:
    return s.data_dir / "tool-files" / tool_id / f"v{number}"


def draft_dir(s: Settings, version: ToolVersion) -> Path:
    digest = hashlib.sha256(json.dumps([version.manifest, version.files], sort_keys=True).encode()).hexdigest()[:16]
    return s.data_dir / "tool-files" / version.tool_id / f"draft-{digest}"


def drop_draft_dirs(s: Settings, tool_id: str) -> None:
    for d in (s.data_dir / "tool-files" / tool_id).glob("draft-*"):
        shutil.rmtree(d, ignore_errors=True)


def materialize(s: Settings, version: ToolVersion) -> Path:
    """Write a version's files to its folder, once. Safe when several processes do it at the same time."""
    target = files_dir(s, version.tool_id, version.number) if version.published_at else draft_dir(s, version)
    if target.is_dir():
        return target
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}")
    shutil.rmtree(tmp, ignore_errors=True)
    for rel, text in version.files.items():
        path = (tmp / rel).resolve()
        if tmp.resolve() not in path.parents:
            raise ValueError(f"tool file path escapes its folder: {rel!r}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.chmod(path, 0o444)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(tmp, target)
    except OSError:                   # another process won the race: use its copy
        shutil.rmtree(tmp, ignore_errors=True)
    return target


def to_tool(s: Settings, row: ToolRow, version: ToolVersion) -> Tool:
    m: dict[str, Any] = version.manifest
    root = materialize(s, version)
    skills = tuple(SkillRef(name=x["name"], dir=root / x["path"]) if x["path"] not in ("", ".")
                   else SkillRef(name=x["name"], dir=root) for x in m.get("skills", []))
    return Tool(
        id=row.id, name=row.name, mark=row.mark or row.id[:2].upper(), description=row.description,
        skills=skills, files_dir=root, repos=tuple(m.get("repos", [])), mcp_servers=tuple(m.get("mcp_servers", [])),
        mcp_tools=tuple(m.get("mcp_tools", [])), atlassian_read=bool(m.get("atlassian_read", False)),
        attachments=bool(m.get("attachments", False)), proposals=tuple(m.get("proposals", [])),
        starter_prompts=tuple(m.get("starter_prompts", [])), model=row.default_model,
        effort=m.get("effort", "medium"), recommended_model=m.get("recommended_model", row.default_model),
        everyone=row.everyone, knowledge=m.get("knowledge", "read"), code_changes=bool(m.get("code_changes", False)),
        oncall_graph=oncall_access(m),
        owner_team_id=row.owner_team_id, owner_team=row.owner_team.name if row.owner_team else "",
        status=row.status, claude_mode=row.claude_mode, has_key=bool(row.claude_key_enc),
        allowed_models=tuple(row.allowed_models or ()), per_user_cap=row.per_user_monthly_cap,
        tool_cap=row.tool_monthly_cap, version_id=version.id, version=version.number, kind=row.kind,
        draft=version.published_at is None,
    )


def draft_tool(db: Session, s: Settings, tool_id: str) -> Tool | None:
    """A tool as its current draft would run, for private test chats. None when it has no draft."""
    row = db.get(ToolRow, tool_id)
    if row is None or row.draft_version_id is None:
        return None
    version = db.get(ToolVersion, row.draft_version_id)
    return to_tool(s, row, version) if version is not None else None


class ToolRegistry:
    def __init__(self, s: Settings) -> None:
        self.s = s
        self._lock = threading.Lock()
        self._stamp: tuple[Any, ...] | None = None
        self._tools: dict[str, Tool] = {}

    def _stamp_of(self, db: Session) -> tuple[Any, ...]:
        return tuple(db.execute(select(func.count(), func.max(ToolRow.updated_at),
                                       func.sum(ToolRow.current_version_id)).select_from(ToolRow)).one())

    def get(self, db: Session) -> dict[str, Tool]:
        """Published tools by id, in name order."""
        stamp = self._stamp_of(db)
        with self._lock:
            if stamp == self._stamp:
                return self._tools
        rows = db.scalars(select(ToolRow).where(ToolRow.status == "published").order_by(ToolRow.name)).all()
        tools: dict[str, Tool] = {}
        for row in rows:
            version = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
            if version is None:
                log.warning("tool %s has no current version; it is hidden", row.id)
                continue
            tools[row.id] = to_tool(self.s, row, version)
        with self._lock:
            self._tools, self._stamp = tools, stamp
            policy.EVERYONE.clear()
            policy.EVERYONE.update(t.id for t in tools.values() if t.everyone)
        return tools
