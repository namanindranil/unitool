"""Skill manifests (skills/*.yaml): what each skill is, which connections and tools it gets."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from platform_api.config import Settings, subst


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    mark: str
    description: str
    entry: Path
    skill_dir: Path
    repos: tuple[str, ...]
    mcp_servers: tuple[str, ...]
    tools: tuple[str, ...]
    atlassian_read: bool
    attachments: bool
    proposals: tuple[str, ...]
    starter_prompts: tuple[str, ...] = field(default_factory=tuple)
    model: str = ""
    effort: str = "medium"

    @property
    def available(self) -> bool:
        return self.entry.is_file()

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "mark": self.mark, "description": self.description,
                "repos": list(self.repos), "connections": self.connection_names(),
                "starterPrompts": list(self.starter_prompts), "available": self.available,
                "model": self.model, "effort": self.effort}

    def connection_names(self) -> list[str]:
        names = []
        if self.atlassian_read:
            names.append("Jira")
        labels = {"mysql-agent": "MySQL replicas", "unitrail": "Unitrail logs", "kapture": "Kapture", "kibana": "Kibana"}
        names += [labels.get(s, s) for s in self.mcp_servers]
        names += ["Code: " + r for r in self.repos]
        return names


def load_skills(s: Settings) -> dict[str, Skill]:
    out: dict[str, Skill] = {}
    for path in sorted(s.skills_dir.glob("*.yaml")):
        m = yaml.safe_load(path.read_text())
        out[m["id"]] = Skill(
            id=m["id"], name=m["name"], mark=m.get("mark", m["id"][:2].upper()), description=m["description"],
            entry=Path(subst(m["entry"], s)), skill_dir=Path(subst(m["skill_dir"], s)),
            repos=tuple(m.get("repos", [])), mcp_servers=tuple(m.get("mcp_servers", [])),
            tools=tuple(m.get("tools", [])), atlassian_read=bool(m.get("atlassian_read", False)),
            attachments=bool(m.get("attachments", False)), proposals=tuple(m.get("proposals", [])),
            starter_prompts=tuple(m.get("starter_prompts", [])),
            model=m.get("model", s.model), effort=m.get("effort", "medium"),
        )
    return out
