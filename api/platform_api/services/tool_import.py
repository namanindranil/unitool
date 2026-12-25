"""One-time import of the tools defined in tools/*.yaml (and their playbook files) into the database.

Runs at start-up when the tools table is empty. Each tool becomes version 1 with all of its skill files, an owning
team, grants, caps and a Claude access mode, as decided for the launch:

| Tool            | Owner   | Who can use it      | Claude access         |
|-----------------|---------|---------------------|-----------------------|
| Info Lookup     | Tech    | everyone            | org key (set by admin) |
| CR solutioning  | Product | Product and Tech    | each user's own login |
| On-call debug   | Tech    | Tech                | each user's own login |
| Kapture Assistant | Tech  | super admins, until granted | each user's own login |

Caps: $5 per person and $40 per tool, per month. Other tools found in tools/*.yaml go to Tech with an org key.

After the import, the database is the source of truth: editing tools/*.yaml or the playbooks changes nothing until a
new version is published from them, keeping each tool's owner, grants, Claude access, models and caps:

    cd api && .venv/bin/python -m platform_api.services.tool_import publish oncall    # or: publish --all

Tools built in the app exist only in the database. Export writes a tool's live version back as tools/<id>.yaml and
playbooks/<id>/, so it can be reviewed and committed like any other change (export, then git diff, then commit):

    cd api && .venv/bin/python -m platform_api.services.tool_import export returns-helper    # or: export --all

Export never deletes: files on disk that the version does not have are listed, and removed only with --prune.
Settings that live in the app (owner, who may use the tool, grants, shares, Claude access and key, caps, allowed
models) are not exported.
"""
from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import Team, TeamTool, ToolRow, ToolSetting, ToolVersion, audit, now
from platform_api.tools import Tool, load_tools, subst

log = logging.getLogger("platform.tools")

MAX_FILE_BYTES = 1_000_000
MAX_BUNDLE_BYTES = 10_000_000
DEFAULT_PER_USER_CAP = 5.0
DEFAULT_TOOL_CAP = 40.0
LAUNCH_PLAN: dict[str, dict[str, Any]] = {
    "qna": {"owner": "Tech", "grants": [], "mode": "org_key"},
    "sonic": {"owner": "Product", "grants": ["Product", "Tech"], "mode": "user_login"},
    "oncall": {"owner": "Tech", "grants": ["Tech"], "mode": "user_login"},
    "kapture-assistant": {"owner": "Tech", "grants": [], "mode": "user_login"},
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
            "recommended_model": tool.recommended_model, "code_changes": tool.code_changes,
            "oncall_graph": tool.oncall_graph}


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
    if current is not None and _same(current.manifest, manifest) and current.files == files and \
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


MANIFEST_KEYS = ("skills", "repos", "mcp_servers", "mcp_tools", "atlassian_read", "attachments", "proposals",
                 "knowledge", "effort", "starter_prompts", "recommended_model", "code_changes",
                 "oncall_graph")


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Same tool content. Builder drafts also carry name, mark and description, which live on the tool itself."""
    defaults: dict[str, Any] = {"code_changes": False, "oncall_graph": "none"}
    return all(a.get(k, defaults.get(k)) == b.get(k, defaults.get(k)) for k in MANIFEST_KEYS)


@dataclass
class Export:
    tool_id: str
    version: int
    manifest_path: Path
    written: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)       # on disk, not in the version
    pruned: list[str] = field(default_factory=list)


def _same_doc(existing: Any, doc: dict[str, Any], s: Settings) -> bool:
    """Whether an existing manifest already says what the export would write, however it is formatted."""
    if not isinstance(existing, dict):
        return False
    def norm(m: dict[str, Any]) -> dict[str, Any]:
        out = {k: m.get(k) for k in ("id", "name", "mark", "description", "model", "effort", "repos", "mcp_servers",
                                     "mcp_tools", "attachments", "proposals", "starter_prompts")}
        out["atlassian_read"] = bool(m.get("atlassian_read", False))
        out["knowledge"] = m.get("knowledge", "readwrite")
        out["code_changes"] = bool(m.get("code_changes", False))
        out["oncall_graph"] = m.get("oncall_graph", "none")
        out["recommended_model"] = m.get("recommended_model", m.get("model"))
        out["skills"] = [(x["name"], subst(x["path"], s).rstrip("/")) for x in m.get("skills", [])]
        out["files_dir"] = subst(m["files_dir"], s).rstrip("/") if m.get("files_dir") else None
        for k in ("repos", "mcp_servers", "mcp_tools", "proposals", "starter_prompts"):
            out[k] = list(out[k] or [])
        return out
    a, b = norm(existing), norm(doc)
    if a["files_dir"] is None:          # one-skill manifests may leave files_dir out
        a["files_dir"] = b["files_dir"]
    return a == b


def export_to_files(db: Session, s: Settings, tool_id: str, prune: bool = False) -> Export:
    """Write a tool's live version as tools/<id>.yaml and its files under the playbooks folder."""
    import yaml
    row = db.get(ToolRow, tool_id)
    if row is None or row.kind != "tool":
        raise KeyError(f"no tool {tool_id!r} in the database")
    v = db.get(ToolVersion, row.current_version_id) if row.current_version_id else None
    if v is None:
        raise KeyError(f"{tool_id} has never been published")
    m = v.manifest
    playbooks = Path(s.env_subst["PLAYBOOKS_DIR"])
    root = (playbooks / tool_id).resolve()
    if playbooks.resolve() not in root.parents:
        raise ValueError(f"tool id {tool_id!r} escapes the playbooks folder")
    out = Export(tool_id, v.number, s.tools_dir / f"{tool_id}.yaml")
    for rel, text in sorted(v.files.items()):
        path = (root / rel).resolve()
        if root not in path.parents:
            raise ValueError(f"file path escapes its folder: {rel!r}")
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            out.unchanged.append(rel)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        out.written.append(rel)
    if root.is_dir():
        on_disk = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
        for rel in sorted(on_disk - set(v.files)):
            if any(part.startswith(".") or part == "__pycache__" for part in rel.split("/")):
                continue                                  # never part of a tool (read_bundle skips them too)
            if prune:
                (root / rel).unlink()
                out.pruned.append(rel)
            else:
                out.extra.append(rel)
    doc: dict[str, Any] = {
        "id": tool_id, "name": row.name, "mark": row.mark, "description": row.description,
        "skills": [{"name": sk["name"], "path": "${PLAYBOOKS_DIR}/" + tool_id + (f"/{sk['path']}" if sk["path"] else "")}
                   for sk in m.get("skills", [])],
        "files_dir": "${PLAYBOOKS_DIR}/" + tool_id,
        "model": row.default_model, "recommended_model": m.get("recommended_model", row.default_model),
        "effort": m.get("effort", "medium"), "knowledge": m.get("knowledge", "read"),
        "repos": list(m.get("repos", [])), "mcp_servers": list(m.get("mcp_servers", [])),
        "mcp_tools": list(m.get("mcp_tools", [])), "atlassian_read": bool(m.get("atlassian_read", False)),
        "attachments": bool(m.get("attachments", False)), "proposals": list(m.get("proposals", [])),
        "starter_prompts": list(m.get("starter_prompts", [])),
        **({"code_changes": True} if m.get("code_changes") else {}),
        **({"oncall_graph": m["oncall_graph"]} if m.get("oncall_graph", "none") != "none" else {}),
    }
    header = (f"# Exported from Unitool: {row.name}, version {v.number}, owned by "
              f"{row.owner_team.name if row.owner_team else '?'}.\n"
              "# Owner, who may use it, shares, Claude access, caps and allowed models are managed in the app.\n"
              "# Publish changes to this file with: python -m platform_api.services.tool_import publish " + tool_id + "\n")
    body = header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120)
    if out.manifest_path.is_file() and _same_doc(yaml.safe_load(out.manifest_path.read_text(encoding="utf-8")), doc,
                                                 s):
        out.unchanged.append(out.manifest_path.name)      # same content: keep the file as written (and its comments)
    else:
        out.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        out.manifest_path.write_text(body, encoding="utf-8")
        out.written.append(out.manifest_path.name)
    audit(db, "tool_exported", skill_id=tool_id, target=row.name, outcome="ok", version=v.number,
          written=len(out.written), pruned=out.pruned)
    db.commit()
    return out


def main(argv: list[str] | None = None) -> int:
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal, init_db
    ap = argparse.ArgumentParser(description="Publish tools from tools/*.yaml and their playbook files, or export "
                                             "tools from the database to them.")
    ap.add_argument("action", choices=["publish", "export"])
    ap.add_argument("tool", nargs="?", default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--prune", action="store_true", help="export: delete files the live version does not have")
    args = ap.parse_args(argv)
    s = get_settings()
    init_db(s.database_url, migrate=s.migrate_on_start)
    if args.action == "export":
        with SessionLocal() as db:
            ids = sorted(r.id for r in db.scalars(select(ToolRow).where(
                ToolRow.kind == "tool", ToolRow.current_version_id.is_not(None)))) if args.all else [args.tool]
            if not ids or not ids[0]:
                print("Name a tool, or pass --all.", file=sys.stderr)
                return 2
            for tool_id in ids:
                try:
                    e = export_to_files(db, s, tool_id, prune=args.prune)
                except (KeyError, ValueError) as exc:
                    print(f"{tool_id}: {exc}", file=sys.stderr)
                    return 1
                print(f"{tool_id}: version {e.version}: {len(e.written)} written, {len(e.unchanged)} unchanged"
                      + (f", {len(e.pruned)} deleted" if e.pruned else ""))
                for rel in e.extra:
                    print(f"  not in version {e.version}, left on disk (use --prune to delete): {rel}")
        return 0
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
