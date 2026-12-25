"""Tools. A tool = MCP servers + one or more skills (playbooks), described by a manifest in tools/<id>.yaml.

Users see and are granted tools. Each skill is a folder with a SKILL.md; a tool's skills are appended to the system
prompt in order. (The database and API still call a tool's id `skill_id`, for history.)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from platform_api.config import Settings, subst

# Models admins can pick per tool (prices per million tokens: input / output; cache reads are cheaper still).
MODEL_OPTIONS = [
    {"id": "claude-haiku-5-5", "label": "Haiku 5.5", "input": 0.10, "output": 0.50,
     "note": "Fastest and cheapest. Good for lookups, summaries and Q&A."},
    {"id": "claude-sonnet-5-5", "label": "Sonnet 5.5", "input": 2.00, "output": 10.00,
     "note": "Balanced. Good for multi-step investigation across code, data and tickets."},
    {"id": "claude-opus-5-5", "label": "Opus 5.5", "input": 4.00, "output": 20.00,
     "note": "Most capable Opus. For the hardest, highest-stakes analysis."},
]
MODEL_IDS: set[str] = {str(m["id"]) for m in MODEL_OPTIONS}

CONNECTION_LABELS = {"mysql-agent": "MySQL replicas", "unitrail": "Unitrail logs", "kapture": "Kapture", "kibana": "Kibana"}


@dataclass(frozen=True)
class SkillRef:
    name: str
    dir: Path

    @property
    def entry(self) -> Path:
        return self.dir / "SKILL.md"


@dataclass(frozen=True)
class Tool:
    id: str
    name: str
    mark: str
    description: str
    skills: tuple[SkillRef, ...]
    files_dir: Path                 # folder the agent may read (skills' relative links resolve inside it)
    repos: tuple[str, ...]
    mcp_servers: tuple[str, ...]
    mcp_tools: tuple[str, ...]      # exact MCP tool names this tool may call
    atlassian_read: bool
    attachments: bool
    proposals: tuple[str, ...]
    starter_prompts: tuple[str, ...] = field(default_factory=tuple)
    model: str = ""
    effort: str = "medium"
    recommended_model: str = ""
    everyone: bool = False          # available to every signed-in user
    knowledge: str = "readwrite"    # readwrite | read | none
    oncall_graph: str = "none"      # the uniware-oncall graph of past tickets: none | read | readwrite
    code_changes: bool = False      # may branch, edit, commit and (with approval) push in its own working copy
    # From the database (phase 2): ownership, Claude access, models, caps and the version that runs
    owner_team_id: int = 0
    owner_team: str = ""
    status: str = "published"
    claude_mode: str = "org_key"    # org_key | user_login
    has_key: bool = False
    allowed_models: tuple[str, ...] = ()
    per_user_cap: float = 5.0
    tool_cap: float = 40.0
    version_id: int | None = None
    version: int = 0
    kind: str = "tool"              # tool | builder
    draft: bool = False             # built from an unpublished version (test chats)

    # older names, used by the runner and the knowledge seed import
    @property
    def entry(self) -> Path:
        return self.skills[0].entry

    @property
    def skill_dir(self) -> Path:
        return self.files_dir

    @property
    def tools(self) -> tuple[str, ...]:
        return self.mcp_tools

    @property
    def available(self) -> bool:
        return bool(self.skills) and all(s.entry.is_file() for s in self.skills)

    def connection_names(self) -> list[str]:
        names = ["Jira"] if self.atlassian_read else []
        names += [CONNECTION_LABELS.get(s, s) for s in self.mcp_servers]
        names += ["Code: " + r for r in self.repos]
        return names

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "mark": self.mark, "description": self.description,
                "skills": [s.name for s in self.skills], "repos": list(self.repos),
                "connections": self.connection_names(), "starterPrompts": list(self.starter_prompts),
                "available": self.available, "model": self.model, "effort": self.effort,
                "recommendedModel": self.recommended_model, "everyone": self.everyone,
                "ownerTeam": self.owner_team, "claudeMode": self.claude_mode,
                "models": [self.model, *[m for m in self.allowed_models if m != self.model]],
                "version": self.version, "kind": self.kind}


def oncall_access(m: dict) -> str:
    level = m.get("oncall_graph", "none")
    if level not in ("none", "read", "readwrite"):
        raise ValueError(f"oncall_graph must be none, read or readwrite, not {level!r}")
    return level


def _skills_from(m: dict, s: Settings) -> tuple[tuple[SkillRef, ...], Path]:
    if m.get("skills"):
        refs = tuple(SkillRef(name=x["name"], dir=Path(subst(x["path"], s))) for x in m["skills"])
    else:                                   # older manifests: one entry file
        entry = Path(subst(m["entry"], s))
        refs = (SkillRef(name=entry.parent.name, dir=entry.parent),)
    if m.get("files_dir"):
        files_dir = Path(subst(m["files_dir"], s))
    elif m.get("skill_dir"):
        files_dir = Path(subst(m["skill_dir"], s))
    elif len(refs) == 1:
        files_dir = refs[0].dir
    else:
        files_dir = Path(os.path.commonpath([str(r.dir) for r in refs]))
    return refs, files_dir


def load_tools(s: Settings) -> dict[str, Tool]:
    out: dict[str, Tool] = {}
    for path in sorted(s.tools_dir.glob("*.yaml")):
        m = yaml.safe_load(path.read_text())
        refs, files_dir = _skills_from(m, s)
        out[m["id"]] = Tool(
            id=m["id"], name=m["name"], mark=m.get("mark", m["id"][:2].upper()), description=m["description"],
            skills=refs, files_dir=files_dir, repos=tuple(m.get("repos", [])),
            mcp_servers=tuple(m.get("mcp_servers", [])), mcp_tools=tuple(m.get("mcp_tools", m.get("tools", []))),
            atlassian_read=bool(m.get("atlassian_read", False)), attachments=bool(m.get("attachments", False)),
            proposals=tuple(m.get("proposals", [])), starter_prompts=tuple(m.get("starter_prompts", [])),
            model=m.get("model", s.model), effort=m.get("effort", "medium"),
            recommended_model=m.get("recommended_model", m.get("model", s.model)),
            everyone=bool(m.get("everyone", False)), knowledge=m.get("knowledge", "readwrite"),
            code_changes=bool(m.get("code_changes", False)), oncall_graph=oncall_access(m),
        )
    return out
