"""Tools as the API and workers use them, built from the database.

Each published tool runs its current version. A version's skill files are written once to a read-only folder
(DATA_DIR/tool-files/<tool>/v<number>/) the first time it is used, so the runner reads them like any other files,
and a version never changes after it is published.

The registry is cached per process and rebuilt when any tool changes (one cheap query per call).
"""
from __future__ import annotations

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
from platform_api.tools import SkillRef, Tool

log = logging.getLogger("platform.tools")


def files_dir(s: Settings, tool_id: str, number: int) -> Path:
    return s.data_dir / "tool-files" / tool_id / f"v{number}"


def materialize(s: Settings, version: ToolVersion) -> Path:
    """Write a version's files to its folder, once. Safe when several processes do it at the same time."""
    target = files_dir(s, version.tool_id, version.number)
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
        everyone=row.everyone, knowledge=m.get("knowledge", "read"),
        owner_team_id=row.owner_team_id, owner_team=row.owner_team.name if row.owner_team else "",
        status=row.status, claude_mode=row.claude_mode, has_key=bool(row.claude_key_enc),
        allowed_models=tuple(row.allowed_models or ()), per_user_cap=row.per_user_monthly_cap,
        tool_cap=row.tool_monthly_cap, version_id=version.id, version=version.number,
    )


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
