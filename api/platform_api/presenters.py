"""Shape database objects into API responses. One place, so every endpoint returns the same fields."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from platform_api.db import Proposal, User
from platform_api.policy import allowed_tool_ids


def iso(dt: datetime | None) -> str | None:
    """SQLite drops timezone info on read; every timestamp is stored in UTC, so label it as UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def user_out(u: User, tool_ids: list[str], pinned: frozenset[str] = frozenset()) -> dict[str, Any]:
    return {"id": u.id, "email": u.email, "name": u.name, "picture": u.picture, "role": u.role,
            "isAdmin": u.is_super_admin, "isTeamAdmin": u.is_team_admin, "locked": u.email in pinned,
            "disabled": u.disabled,
            "team": {"id": u.team.id, "name": u.team.name, "system": u.team.system} if u.team else None,
            "skills": allowed_tool_ids(u, tool_ids), "extraSkills": [x.skill_id for x in u.extra_skills],
            "lastSeenAt": iso(u.last_seen_at), "createdAt": iso(u.created_at)}


def proposal_out(p: Proposal) -> dict[str, Any]:
    return {"id": p.id, "runId": p.run_id, "kind": p.kind, "target": p.target, "body": p.body, "status": p.status,
            "result": p.result, "createdAt": iso(p.created_at), "decidedAt": iso(p.decided_at)}
