"""One-time import of the tools defined in tools/*.yaml (and their playbook files) into the database.

Runs at start-up when the tools table is empty. Each tool becomes version 1 with all of its skill files, an owning
team, grants, caps and a Claude access mode, as decided for the launch:

| Tool            | Owner   | Who can use it      | Claude access         |
|-----------------|---------|---------------------|-----------------------|
| Info Lookup     | Tech    | everyone            | org key (set by admin) |
| CR solutioning  | Product | Product and Tech    | each user's own login |
| On-call debug   | Tech    | Tech                | each user's own login |

Caps: $5 per person and $40 per tool, per month. Other tools found in tools/*.yaml go to Tech with an org key.

After the import, the database is the source of truth: editing tools/*.yaml or the playbooks changes nothing until a
new version is published from them, keeping each tool's owner, grants, Claude access, models and caps:

    cd api && .venv/bin/python -m platform_api.services.tool_import publish oncall    # or: publish --all
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import Team, TeamTool, ToolRow, ToolSetting, ToolVersion, audit, now
from platform_api.tools import Tool, load_tools

log = logging.getLogger("platform.tools")

MAX_FILE_BYTES = 1_000_000
MAX_BUNDLE_BYTES = 10_000_000
DEFAULT_PER_USER_CAP = 5.0
DEFAULT_TOOL_CAP = 40.0
LAUNCH_PLAN: dict[str, dict[str, Any]] = {
    "qna": {"owner": "Tech", "grants": [], "mode": "org_key"},
    "sonic": {"owner": "Product", "grants": ["Product", "Tech"], "mode": "user_login"},
    "oncall": {"owner": "Tech", "grants": ["Tech"], "mode": "user_login"},
}
TEAM_DESCRIPTIONS = {"Tech": "Engineering and platform.", "Product": "Product management."}


def team_named(db: Session, name: str) -> Team:
    team = db.scalar(select(Team).where(func.lower(Team.name) == name.lower()))
    if team is None:
        team = Team(name=name, description=TEAM_DESCRIPTIONS.get(name, ""))
        db.add(team)
        db.flush()
    return team


def read_bundle(root: Path) -> dict[str, str]:
    """Every text file under a tool's files folder, by relative path."""
    files: dict[str, str] = {}
    total = 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if not path.is_file() or any(part.startswith(".") or part == "__pycache__" for part in rel.split("/")):
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            log.warning("skipping %s: larger than %d bytes", rel, MAX_FILE_BYTES)
            continue
        try:
            files[rel] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            log.warning("skipping %s: not a text file", rel)
            continue
        total += size
        if total > MAX_BUNDLE_BYTES:
            raise ValueError(f"tool files under {root} exceed {MAX_BUNDLE_BYTES} bytes")
    return files


def manifest_of(tool: Tool) -> dict[str, Any]:
    root = tool.files_dir.resolve()
    skills = []
    for ref in tool.skills:
        rel = ref.dir.resolve().relative_to(root).as_posix()
        skills.append({"name": ref.name, "path": "" if rel == "." else rel})
    return {"skills": skills, "repos": list(tool.repos), "mcp_servers": list(tool.mcp_servers),
            "mcp_tools": list(tool.mcp_tools), "atlassian_read": tool.atlassian_read,
            "attachments": tool.attachments, "proposals": list(tool.proposals), "knowledge": tool.knowledge,
            "effort": tool.effort, "starter_prompts": list(tool.starter_prompts),
            "recommended_model": tool.recommended_model}


def import_if_empty(db: Session, s: Settings) -> int:
    if db.scalar(select(func.count()).select_from(ToolRow)):
        return 0
    try:
        yaml_tools = load_tools(s)
    except FileNotFoundError:
        yaml_tools = {}
    overrides = {r.tool_id: r.model for r in db.scalars(select(ToolSetting))}
    imported = 0
    for tool in yaml_tools.values():
        plan = LAUNCH_PLAN.get(tool.id, {"owner": "Tech", "grants": [], "mode": "org_key"})
        owner = team_named(db, plan["owner"])
        row = ToolRow(id=tool.id, name=tool.name, mark=tool.mark, description=tool.description,
                      owner_team_id=owner.id, status="published", everyone=tool.everyone,
                      claude_mode=plan["mode"], default_model=overrides.get(tool.id, tool.model),
                      allowed_models=[], per_user_monthly_cap=DEFAULT_PER_USER_CAP,
                      tool_monthly_cap=DEFAULT_TOOL_CAP)
        db.add(row)
        db.flush()
        version = ToolVersion(tool_id=tool.id, number=1, manifest=manifest_of(tool),
                              files=read_bundle(tool.files_dir), published_at=now())
        db.add(version)
        db.flush()
        row.current_version_id = version.id
        for team_name in plan["grants"]:
            team = team_named(db, team_name)
            if not db.get(TeamTool, (team.id, tool.id)):
                db.add(TeamTool(team_id=team.id, tool_id=tool.id))
        imported += 1
    if imported:
        audit(db, "tools_imported", outcome="ok", tools=sorted(yaml_tools))
    db.commit()
    if imported:
        log.info("imported %d tools from %s", imported, s.tools_dir)
    return imported


def prepare(db: Session, s: Settings) -> None:
    """At start-up: import the tools once, record the platform's own connectors once, and keep the tool builder on
    the skill shipped with this release."""
    from platform_api.services.connector_admin import seed_catalog
    import_if_empty(db, s)
    seed_catalog(db)
    ensure_builder(db)


BUILDER_ID = "builder"
BUILDER_SKILL = Path(__file__).resolve().parents[1] / "builder_skill" / "SKILL.md"


def ensure_builder(db: Session) -> int | None:
    """The tool builder is a platform tool owned by Tech, on an org key that Tech's admins set. Its instructions ship
    with Unitool; a release that changes them publishes a new version. Returns the new version number, if any."""
    text = BUILDER_SKILL.read_text(encoding="utf-8")
    manifest = {"skills": [{"name": "tool-builder", "path": ""}], "repos": [], "mcp_servers": [], "mcp_tools": [],
                "atlassian_read": False, "attachments": False, "proposals": [], "knowledge": "none",
                "effort": "medium", "starter_prompts": [], "recommended_model": "claude-sonnet-5-5"}
    row = db.get(ToolRow, BUILDER_ID)
    if row is None:
        row = ToolRow(id=BUILDER_ID, name="Tool builder", mark="TB", kind="builder", status="published",
                      description="Drafts a tool's instructions and settings with a team admin.",
                      owner_team_id=team_named(db, "Tech").id, claude_mode="org_key",
                      default_model="claude-sonnet-5-5", allowed_models=[], per_user_monthly_cap=DEFAULT_PER_USER_CAP,
                      tool_monthly_cap=DEFAULT_TOOL_CAP)
        db.add(row)
        db.flush()
    current = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
    if current is not None and current.files == {"SKILL.md": text} and current.manifest == manifest:
        return None
    number = (db.scalar(select(func.max(ToolVersion.number)).where(ToolVersion.tool_id == BUILDER_ID)) or 0) + 1
    version = ToolVersion(tool_id=BUILDER_ID, number=number, manifest=manifest, files={"SKILL.md": text},
                          published_at=now())
    db.add(version)
    db.flush()
    row.current_version_id, row.updated_at = version.id, now()
    audit(db, "tool_version_published", skill_id=BUILDER_ID, target=row.name, outcome="ok", version=number,
          source="release")
    db.commit()
    return number


def publish_from_files(db: Session, s: Settings, tool_id: str) -> int | None:
    """Publish tools/<id>.yaml and its files as the tool's next version. Returns the new version number, or None when
    nothing changed. A tool not in the database yet is imported as version 1."""
    yaml_tools = load_tools(s)
    if tool_id not in yaml_tools:
        raise KeyError(f"no tools/{tool_id}.yaml")
    tool = yaml_tools[tool_id]
    row = db.get(ToolRow, tool_id)
    if row is None:
        plan = LAUNCH_PLAN.get(tool_id, {"owner": "Tech", "grants": [], "mode": "org_key"})
        row = ToolRow(id=tool_id, name=tool.name, mark=tool.mark, description=tool.description,
                      owner_team_id=team_named(db, plan["owner"]).id, status="published", everyone=tool.everyone,
                      claude_mode=plan["mode"], default_model=tool.model, allowed_models=[],
                      per_user_monthly_cap=DEFAULT_PER_USER_CAP, tool_monthly_cap=DEFAULT_TOOL_CAP)
        db.add(row)
        db.flush()
    manifest, files = manifest_of(tool), read_bundle(tool.files_dir)
    current = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
    if current is not None and current.manifest == manifest and current.files == files and \
            (row.name, row.mark, row.description) == (tool.name, tool.mark, tool.description):
        return None
    number = (db.scalar(select(func.max(ToolVersion.number)).where(ToolVersion.tool_id == tool_id)) or 0) + 1
    version = ToolVersion(tool_id=tool_id, number=number, manifest=manifest, files=files, published_at=now())
    db.add(version)
    db.flush()
    row.current_version_id, row.updated_at = version.id, now()
    row.name, row.mark, row.description = tool.name, tool.mark, tool.description
    audit(db, "tool_version_published", skill_id=tool_id, target=tool.name, outcome="ok", version=number,
          source="files")
    db.commit()
    return number


def main(argv: list[str] | None = None) -> int:
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal, init_db
    ap = argparse.ArgumentParser(description="Publish tools from tools/*.yaml and their playbook files.")
    ap.add_argument("action", choices=["publish"])
    ap.add_argument("tool", nargs="?", default="")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args(argv)
    s = get_settings()
    init_db(s.database_url, migrate=s.migrate_on_start)
    ids = sorted(load_tools(s)) if args.all else [args.tool]
    if not ids or not ids[0]:
        print("Name a tool, or pass --all.", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        for tool_id in ids:
            try:
                number = publish_from_files(db, s, tool_id)
            except (KeyError, ValueError) as exc:
                print(f"{tool_id}: {exc}", file=sys.stderr)
                return 1
            print(f"{tool_id}: " + (f"published version {number}" if number else "unchanged"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
