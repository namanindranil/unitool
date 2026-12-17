"""Usage and audit reports.

Super admins see every team; team admins see their own team. Nobody sees chat text or titles here: usage per chat is
reported by chat id, tool, person, turns and cost only.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from platform_api.db import Audit, Proposal, Run, User, now
from platform_api.presenters import iso
from platform_api.tools import Tool


def _blank() -> dict[str, Any]:
    return {"runs": 0, "failed": 0, "costUsd": 0.0, "inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0,
            "durationMs": 0, "toolCalls": 0, "guardBlocks": 0}


def _add(acc: dict[str, Any], r: Run) -> None:
    acc["runs"] += 1
    acc["failed"] += r.status == "failed"
    acc["costUsd"] += r.cost_usd
    acc["inputTokens"] += r.input_tokens + r.cache_write_tokens
    acc["outputTokens"] += r.output_tokens
    acc["cacheReadTokens"] += r.cache_read_tokens
    acc["durationMs"] += r.duration_ms
    acc["toolCalls"] += r.tool_calls
    acc["guardBlocks"] += r.guard_blocks


def _user_ref(u: User) -> dict[str, Any]:
    return {"id": u.id, "name": u.name, "email": u.email, "role": u.role, "team": u.team.name if u.team else None}


def usage(db: Session, tools: dict[str, Tool], days: int, team_id: int | None = None) -> dict[str, Any]:
    """Usage over `days`, for one team (team_id) or everyone."""
    days = max(1, min(days, 365))
    since = now() - timedelta(days=days)
    user_q = select(User) if team_id is None else select(User).where(User.team_id == team_id)
    users = {u.id: u for u in db.scalars(user_q)}
    run_q = select(Run).where(Run.created_at >= since)
    prop_q = select(Proposal).where(Proposal.created_at >= since)
    if team_id is not None:
        run_q = run_q.where(Run.user_id.in_(list(users) or [-1]))
        prop_q = prop_q.where(Proposal.user_id.in_(list(users) or [-1]))
    runs = db.scalars(run_q).all()
    approvals = db.scalars(prop_q).all()

    total = _blank()
    by_user: dict[int, dict[str, Any]] = {}
    by_tool: dict[str, dict[str, Any]] = {}
    by_day: dict[str, dict[str, Any]] = {}
    by_chat: dict[str, dict[str, Any]] = {}
    for r in runs:
        bc = by_chat.setdefault(r.conversation_id, {**_blank(), "userId": r.user_id, "skillId": r.skill_id,
                                                    "lastRunAt": None})
        _add(bc, r)
        if bc["lastRunAt"] is None or r.created_at > bc["lastRunAt"]:
            bc["lastRunAt"] = r.created_at
        _add(total, r)
        bu = by_user.setdefault(r.user_id, {**_blank(), "skills": {}, "lastRunAt": None})
        _add(bu, r)
        _add(bu["skills"].setdefault(r.skill_id, _blank()), r)
        if bu["lastRunAt"] is None or r.created_at > bu["lastRunAt"]:
            bu["lastRunAt"] = r.created_at
        _add(by_tool.setdefault(r.skill_id, _blank()), r)
        _add(by_day.setdefault(r.created_at.date().isoformat(), _blank()), r)
    posted: dict[int, dict[str, int]] = {}
    for p in approvals:
        d = posted.setdefault(p.user_id, {"drafted": 0, "posted": 0, "discarded": 0})
        d["drafted"] += 1
        d["posted"] += p.status == "posted"
        d["discarded"] += p.status == "discarded"

    def tool_name(tid: str) -> str:
        return tools[tid].name if tid in tools else tid

    return {
        "days": days, "total": total,
        "byUser": sorted([{"user": _user_ref(users[uid]),
                           **{k: v for k, v in acc.items() if k not in ("lastRunAt", "skills")},
                           "lastRunAt": iso(acc["lastRunAt"]),
                           "skills": [{"skillId": sid, "name": tool_name(sid), **sacc}
                                      for sid, sacc in acc["skills"].items()],
                           "writes": posted.get(uid, {"drafted": 0, "posted": 0, "discarded": 0})}
                          for uid, acc in by_user.items() if uid in users], key=lambda x: -float(x["costUsd"])),
        "bySkill": [{"skillId": sid, "name": tool_name(sid), **acc}
                    for sid, acc in sorted(by_tool.items(), key=lambda kv: -float(kv[1]["costUsd"]))],
        "byDay": [{"day": d, **acc} for d, acc in sorted(by_day.items())],
        # Per chat: who, which tool, how much. Never the chat's title or text.
        "byChat": sorted([{"chatId": cid, "user": _user_ref(users[acc["userId"]]) if acc["userId"] in users else None,
                           "skillId": acc["skillId"], "tool": tool_name(acc["skillId"]),
                           **{k: v for k, v in acc.items() if k not in ("userId", "skillId", "lastRunAt")},
                           "lastRunAt": iso(acc["lastRunAt"])}
                          for cid, acc in by_chat.items()], key=lambda x: -float(x["costUsd"]))[:200],
        "teamId": team_id,
    }


def audit_log(db: Session, limit: int, action: str) -> list[dict[str, Any]]:
    q = select(Audit).order_by(Audit.id.desc()).limit(max(1, min(limit, 1000)))
    if action:
        q = q.where(Audit.action == action)
    users = {u.id: u for u in db.scalars(select(User))}
    return [{"id": a.id, "at": iso(a.at), "action": a.action, "skillId": a.skill_id, "target": a.target,
             "outcome": a.outcome, "detail": a.detail,
             "user": {"id": a.user_id, "name": users[a.user_id].name} if a.user_id in users else None}
            for a in db.scalars(q)]
