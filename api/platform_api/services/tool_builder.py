"""Building tools: drafts, their files and settings, publishing, and rolling back.

- A team admin (or super admin) starts a tool for their team. It is a draft: nobody can use it yet.
- A tool has at most one draft version. Editing a published tool starts a draft copied from its current version.
- Files are markdown or text only. Every folder with a SKILL.md is one skill (a SKILL.md at the top is a skill named
  after the tool). Uploads are read in the browser and saved here as text: no zip files, no binaries.
- Connectors must be approved for the owning team. The exact MCP tools a version may call are fixed when it is
  published, from what reviewers allowed at that moment.
- Publishing checks the draft, freezes it as the next version and makes it current. Knowledge write access needs a
  super admin. Any earlier version can be made current again.
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import Team, TeamTool, ToolRow, ToolSettingChange, ToolVersion, User, audit, now
from platform_api.policy import Action, require
from platform_api.presenters import iso
from platform_api.services import connector_admin
from platform_api.services.tool_registry import drop_draft_dirs
from platform_api.tools import MODEL_IDS

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,38}$")
PATH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*\.(md|txt)$")
RESERVED_IDS = {"builder", "new", "managed", "admin"}
MAX_FILE = 1_000_000
MAX_TOTAL = 10_000_000
MAX_FILES = 200
KNOWLEDGE = ("none", "read", "readwrite")
EFFORTS = ("low", "medium", "high")
PROPOSALS = ("jira_comment",)
DEFAULT_MODEL = "claude-sonnet-5-5"

PLACEHOLDER = "Describe the job in one or two sentences."
SKILL_TEMPLATE = """# {name}

## What this tool does
{placeholder}

## How to work
1. ...

## Rules
- Never guess: say what you could not check.
"""


def _manifest(row_name: str, mark: str, description: str) -> dict[str, Any]:
    return {"name": row_name, "mark": mark, "description": description, "skills": [], "repos": [],
            "mcp_servers": [], "mcp_tools": [], "atlassian_read": False, "attachments": False, "proposals": [],
            "knowledge": "read", "effort": "medium", "starter_prompts": [], "recommended_model": DEFAULT_MODEL}


def _skills_of(files: dict[str, str], tool_id: str) -> list[dict[str, str]]:
    """Every folder with a SKILL.md is a skill; a top-level SKILL.md is a skill named after the tool."""
    out = []
    for path in sorted(files):
        if path == "SKILL.md":
            out.append({"name": tool_id, "path": ""})
        elif path.endswith("/SKILL.md"):
            folder = path[: -len("/SKILL.md")]
            out.append({"name": folder.split("/")[-1], "path": folder})
    return out


# ---------- creating and editing ----------

def create(db: Session, actor: User, body: dict[str, Any]) -> dict[str, Any]:
    require(actor, Action.TOOL_CREATE)
    tool_id = str(body.get("id", "")).strip().lower()
    if not ID_RE.match(tool_id) or tool_id in RESERVED_IDS:
        raise HTTPException(400, "Give it a short id: lowercase letters, digits and dashes, starting with a letter.")
    if db.get(ToolRow, tool_id) is not None:
        raise HTTPException(409, "A tool with that id exists.")
    name = str(body.get("name", "")).strip()[:80]
    if not name:
        raise HTTPException(400, "Give the tool a name.")
    team_id = body.get("teamId") if actor.is_super_admin and body.get("teamId") else actor.team_id
    team = db.get(Team, team_id) if team_id else None
    if team is None or team.system:
        raise HTTPException(400, "Tools belong to a team. Join a team (not Unassigned) first.")
    mark = (str(body.get("mark", "")).strip() or name[:2]).upper()[:4]
    description = str(body.get("description", "")).strip()[:500]
    row = ToolRow(id=tool_id, name=name, mark=mark, description=description, owner_team_id=team.id, status="draft",
                  claude_mode="org_key", default_model=DEFAULT_MODEL, allowed_models=[], created_by=actor.id)
    db.add(row)
    db.flush()
    files = {f"{tool_id}/SKILL.md": SKILL_TEMPLATE.format(name=name, placeholder=PLACEHOLDER)}
    manifest = _manifest(name, mark, description) | {"skills": _skills_of(files, tool_id)}
    version = ToolVersion(tool_id=tool_id, number=1, manifest=manifest, files=files, created_by=actor.id)
    db.add(version)
    db.flush()
    row.draft_version_id = version.id
    audit(db, "tool_created", user_id=actor.id, skill_id=tool_id, target=name, outcome="draft", team=team.name)
    db.commit()
    return draft_out(db, row, actor)


def _managed_row(db: Session, actor: User, tool_id: str) -> ToolRow:
    row = db.get(ToolRow, tool_id)
    if row is None or row.kind != "tool":
        raise HTTPException(404, "Unknown tool")
    require(actor, Action.TOOL_MANAGE, row)
    return row


def _draft(db: Session, row: ToolRow) -> ToolVersion:
    version = db.get(ToolVersion, row.draft_version_id) if row.draft_version_id else None
    if version is None:
        raise HTTPException(409, "This tool has no draft. Start editing first.")
    return version


def start_edit(db: Session, actor: User, tool_id: str) -> dict[str, Any]:
    """A draft copied from the current version (or the existing draft)."""
    row = _managed_row(db, actor, tool_id)
    if row.draft_version_id is None:
        current = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
        if current is None:
            raise HTTPException(409, "This tool has nothing to edit.")
        number = (db.scalar(select(func.max(ToolVersion.number)).where(ToolVersion.tool_id == row.id)) or 0) + 1
        manifest = {**_manifest(row.name, row.mark, row.description), **current.manifest,
                    "name": row.name, "mark": row.mark, "description": row.description}
        draft = ToolVersion(tool_id=row.id, number=number, manifest=manifest, files=dict(current.files),
                            created_by=actor.id)
        db.add(draft)
        db.flush()
        row.draft_version_id = draft.id
        audit(db, "tool_draft_started", user_id=actor.id, skill_id=row.id, target=row.name, outcome="ok",
              version=number)
        db.commit()
    return draft_out(db, row, actor)


def get(db: Session, actor: User, tool_id: str) -> dict[str, Any]:
    return draft_out(db, _managed_row(db, actor, tool_id), actor)


def update(db: Session, actor: User, tool_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    row = _managed_row(db, actor, tool_id)
    draft = _draft(db, row)
    m = dict(draft.manifest)
    if changes.get("name") is not None:
        name = str(changes["name"]).strip()[:80]
        if not name:
            raise HTTPException(400, "Give the tool a name.")
        m["name"] = name
    if changes.get("mark") is not None:
        m["mark"] = str(changes["mark"]).strip().upper()[:4]
    if changes.get("description") is not None:
        m["description"] = str(changes["description"]).strip()[:500]
    if changes.get("starterPrompts") is not None:
        prompts = [str(p).strip()[:300] for p in changes["starterPrompts"] if str(p).strip()]
        m["starter_prompts"] = prompts[:8]
    if changes.get("knowledge") is not None:
        if changes["knowledge"] not in KNOWLEDGE:
            raise HTTPException(400, f"Knowledge access must be one of {list(KNOWLEDGE)}")
        m["knowledge"] = changes["knowledge"]
    if changes.get("effort") is not None:
        if changes["effort"] not in EFFORTS:
            raise HTTPException(400, f"Effort must be one of {list(EFFORTS)}")
        m["effort"] = changes["effort"]
    if changes.get("recommendedModel") is not None:
        if changes["recommendedModel"] not in MODEL_IDS:
            raise HTTPException(400, "Unknown model")
        m["recommended_model"] = changes["recommendedModel"]
    for key, field in (("attachments", "attachments"), ("atlassianRead", "atlassian_read")):
        if changes.get(key) is not None:
            m[field] = bool(changes[key])
    if changes.get("proposals") is not None:
        bad = set(changes["proposals"]) - set(PROPOSALS)
        if bad:
            raise HTTPException(400, f"Unknown write actions: {sorted(bad)}")
        m["proposals"] = sorted(set(changes["proposals"]))
    if changes.get("connectors") is not None:
        approved = connector_admin.approved_for_team(db, row.owner_team_id)
        wanted = list(dict.fromkeys(changes["connectors"]))
        missing = [c for c in wanted if c not in approved]
        if missing:
            raise HTTPException(400, f"Not approved for {row.owner_team.name}: {missing}. Request them first.")
        m["mcp_servers"] = wanted
        m["mcp_tools"] = [t for t in m.get("mcp_tools", []) if any(t.startswith(f"mcp__{c}__") for c in wanted)]
    draft.manifest = m
    _touch(db, row, actor, "settings")
    return draft_out(db, row, actor)


def write_file(db: Session, actor: User, tool_id: str, path: str, content: str) -> dict[str, Any]:
    row = _managed_row(db, actor, tool_id)
    draft = _draft(db, row)
    path = path.strip()
    if not PATH_RE.match(path) or ".." in path.split("/"):
        raise HTTPException(400, "Files must be .md or .txt, with a plain relative path such as my-skill/SKILL.md.")
    if "\x00" in content:
        raise HTTPException(400, "That is not a text file.")
    size = len(content.encode())
    if size > MAX_FILE:
        raise HTTPException(400, f"Files are limited to {MAX_FILE // 1_000_000} MB.")
    files = dict(draft.files)
    files[path] = content
    if len(files) > MAX_FILES or sum(len(v.encode()) for v in files.values()) > MAX_TOTAL:
        raise HTTPException(400, f"A tool is limited to {MAX_FILES} files and {MAX_TOTAL // 1_000_000} MB in all.")
    draft.files = files
    draft.manifest = {**draft.manifest, "skills": _skills_of(files, row.id)}
    _touch(db, row, actor, "file", path=path, bytes=size)
    return draft_out(db, row, actor)


def delete_file(db: Session, actor: User, tool_id: str, path: str) -> dict[str, Any]:
    row = _managed_row(db, actor, tool_id)
    draft = _draft(db, row)
    if path not in draft.files:
        raise HTTPException(404, "No such file")
    files = {k: v for k, v in draft.files.items() if k != path}
    draft.files = files
    draft.manifest = {**draft.manifest, "skills": _skills_of(files, row.id)}
    _touch(db, row, actor, "file_deleted", path=path)
    return draft_out(db, row, actor)


def _touch(db: Session, row: ToolRow, actor: User, what: str, **detail: Any) -> None:
    row.updated_at = now()            # tests of the draft pick the change up from the next message
    audit(db, "tool_draft_changed", user_id=actor.id, skill_id=row.id, target=row.name, outcome=what, **detail)
    db.commit()


def discard(db: Session, actor: User, tool_id: str) -> dict[str, Any]:
    """Throw the draft away. A tool that was never published goes with it."""
    row = _managed_row(db, actor, tool_id)
    draft = _draft(db, row)
    row.draft_version_id = None
    db.delete(draft)
    audit(db, "tool_draft_discarded", user_id=actor.id, skill_id=row.id, target=row.name, outcome="ok")
    if row.current_version_id is None:
        db.delete(row)
        db.commit()
        return {"deleted": True}
    db.commit()
    return {"deleted": False, "id": row.id}


# ---------- publishing ----------

def problems(db: Session, row: ToolRow, draft: ToolVersion, actor: User) -> list[str]:
    """What stops this draft from being published, in plain words."""
    out = []
    m = draft.manifest
    if not m.get("name") or not m.get("description"):
        out.append("Give the tool a name and a one-line description.")
    if not m.get("skills"):
        out.append("Add at least one skill (a SKILL.md file).")
    for skill in m.get("skills", []):
        path = f"{skill['path']}/SKILL.md" if skill["path"] else "SKILL.md"
        text = draft.files.get(path, "")
        if len(text.strip()) < 40 or PLACEHOLDER in text:
            out.append(f"Write the instructions in {path}.")
    if row.per_user_monthly_cap <= 0 or row.tool_monthly_cap <= 0:
        out.append("Set the monthly caps.")
    if row.claude_mode == "org_key" and not row.claude_key_enc:
        out.append("Set the tool's Claude key, or let it run on each person's own Claude account.")
    approved = connector_admin.approved_for_team(db, row.owner_team_id)
    for c in m.get("mcp_servers", []):
        if c not in approved:
            out.append(f"The {c} connector is not approved for {row.owner_team.name} yet.")
    if m.get("knowledge") == "readwrite" and not actor.is_super_admin:
        out.append("Saving to the knowledge base needs a super admin to publish.")
    if m.get("oncall_graph") == "readwrite" and not actor.is_super_admin:
        out.append("Saving to the on-call graph needs a super admin to publish.")
    return out


def publish(db: Session, s: Settings, actor: User, tool_id: str, grant_team: bool) -> dict[str, Any]:
    row = _managed_row(db, actor, tool_id)
    draft = _draft(db, row)
    issues = problems(db, row, draft, actor)
    if issues:
        raise HTTPException(409, " ".join(issues))
    approved = connector_admin.approved_for_team(db, row.owner_team_id)
    m = dict(draft.manifest)
    m["mcp_tools"] = sorted(f"mcp__{c}__{t}" for c in m.get("mcp_servers", []) for t in approved.get(c, []))
    draft.manifest, draft.published_at = m, now()
    old = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
    row.current_version_id, row.draft_version_id, row.status = draft.id, None, "published"
    row.name, row.mark, row.description = m["name"], m.get("mark") or row.mark, m["description"]
    row.updated_at = now()
    db.add(ToolSettingChange(tool_id=row.id, field="version", old_value=f"v{old.number}" if old else "",
                             new_value=f"v{draft.number}", user_id=actor.id))
    if grant_team and db.get(TeamTool, (row.owner_team_id, row.id)) is None:
        db.add(TeamTool(team_id=row.owner_team_id, tool_id=row.id))
    audit(db, "tool_version_published", user_id=actor.id, skill_id=row.id, target=row.name, outcome="ok",
          version=draft.number, source="builder", tools=m["mcp_tools"])
    db.commit()
    drop_draft_dirs(s, row.id)
    return {"id": row.id, "version": draft.number}


def versions(db: Session, actor: User, tool_id: str) -> list[dict[str, Any]]:
    row = _managed_row(db, actor, tool_id)
    users = {u.id: u for u in db.scalars(select(User))}
    rows = db.scalars(select(ToolVersion).where(ToolVersion.tool_id == row.id).order_by(ToolVersion.number.desc()))
    return [{"number": v.number, "publishedAt": iso(v.published_at), "createdAt": iso(v.created_at),
             "current": v.id == row.current_version_id, "draft": v.id == row.draft_version_id,
             "by": users[v.created_by].name if v.created_by in users else None,
             "skills": [x["name"] for x in v.manifest.get("skills", [])],
             "connectors": list(v.manifest.get("mcp_servers", []))} for v in rows]


def restore(db: Session, actor: User, tool_id: str, number: int) -> dict[str, Any]:
    row = _managed_row(db, actor, tool_id)
    v = db.scalar(select(ToolVersion).where(ToolVersion.tool_id == row.id, ToolVersion.number == number))
    if v is None or v.published_at is None:
        raise HTTPException(404, "No such published version")
    if v.id == row.current_version_id:
        return {"id": row.id, "version": number, "changed": False}
    old = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
    row.current_version_id, row.updated_at = v.id, now()
    db.add(ToolSettingChange(tool_id=row.id, field="version", old_value=f"v{old.number}" if old else "",
                             new_value=f"v{number}", user_id=actor.id))
    audit(db, "tool_version_restored", user_id=actor.id, skill_id=row.id, target=row.name, outcome="ok",
          version=number, previous=old.number if old else None)
    db.commit()
    return {"id": row.id, "version": number, "changed": True}


# ---------- reading ----------

def draft_out(db: Session, row: ToolRow, actor: User | None = None) -> dict[str, Any]:
    draft = db.get(ToolVersion, row.draft_version_id) if row.draft_version_id else None
    current = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
    approved = connector_admin.approved_for_team(db, row.owner_team_id)
    out: dict[str, Any] = {"id": row.id, "name": row.name, "status": row.status, "ownerTeam": row.owner_team.name if row.owner_team
                           else "", "ownerTeamId": row.owner_team_id, "currentVersion": current.number if current
                           else None, "draft": None,
                           "availableConnectors": [{"id": c, "tools": tools} for c, tools in sorted(approved.items())]}
    if draft is not None:
        m = draft.manifest
        out["draft"] = {
            "version": draft.number, "name": m.get("name", row.name), "mark": m.get("mark", row.mark),
            "description": m.get("description", row.description), "starterPrompts": m.get("starter_prompts", []),
            "knowledge": m.get("knowledge", "read"), "effort": m.get("effort", "medium"),
            "recommendedModel": m.get("recommended_model", DEFAULT_MODEL), "attachments": m.get("attachments", False),
            "atlassianRead": m.get("atlassian_read", False), "proposals": m.get("proposals", []),
            "connectors": m.get("mcp_servers", []), "skills": m.get("skills", []),
            "files": [{"path": p, "size": len(c.encode()), "content": c} for p, c in sorted(draft.files.items())],
            "problems": problems(db, row, draft, actor) if actor is not None else [],
        }
    return out
