"""Monthly spend caps per person and per tool, run budgets, and requests for more.

- Caps reset on the 1st of each month, India time.
- A person's cap on a tool: their override (spend_caps) if one is set, else the tool's per-person default. People
  who have the tool through a share may also have a lower cap set by their own team's admin (shares, phase 2).
- Spent = cost of this month's finished runs + the budget reserved by runs queued or in progress.
- Before a run starts it reserves min(what is left for the person, what is left for the tool, the per-run limit),
  and Claude Code is started with that as its hard budget (--max-budget-usd), so a run cannot overshoot.
- At 80% of either cap the person sees a warning; with nothing left, new messages are refused before queueing.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from platform_api.db import CapRequest, Run, SpendCap, ToolRow, ToolShare, User, audit, now
from platform_api.presenters import iso
from platform_api.tools import Tool

IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")
MIN_RUN_BUDGET = 0.05          # below this a run could not do anything useful: refuse instead
WARN_AT = 0.8
ACTIVE = ("queued", "running")


def month_start(at: datetime | None = None) -> datetime:
    local = (at or now()).astimezone(IST)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def next_reset(at: datetime | None = None) -> datetime:
    local = (at or now()).astimezone(IST)
    first = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return (first + timedelta(days=32)).replace(day=1).astimezone(UTC)


def _spent_expr():
    """Finished runs count what they cost; runs not finished yet count what they reserved."""
    return func.coalesce(func.sum(case((Run.status.in_(ACTIVE), Run.budget_reserved_usd), else_=Run.cost_usd)), 0.0)


def spent(db: Session, tool_id: str, user_id: int | None = None, exclude_run: str | None = None) -> float:
    q = select(_spent_expr()).where(Run.skill_id == tool_id, Run.created_at >= month_start())
    if user_id is not None:
        q = q.where(Run.user_id == user_id)
    if exclude_run:
        q = q.where(Run.id != exclude_run)
    return float(db.scalar(q) or 0.0)


def user_cap(db: Session, tool: Tool, user_id: int) -> float:
    override = db.get(SpendCap, (tool.id, user_id))
    base = override.monthly_cap if override is not None else tool.per_user_cap
    user = db.get(User, user_id)
    lower = _share_caps(db, tool).get(user.team_id) if user is not None else None
    return min(base, lower) if lower is not None else base


def _share_caps(db: Session, tool: Tool) -> dict[int, float]:
    """Lower caps the receiving teams' admins set for their members, by team (never for the owning team)."""
    rows = db.scalars(select(ToolShare).where(ToolShare.tool_id == tool.id, ToolShare.status == "accepted",
                                              ToolShare.team_cap.is_not(None))).all()
    return {s.to_team_id: float(s.team_cap) for s in rows if s.team_cap is not None and
            s.to_team_id != tool.owner_team_id}


@dataclass(frozen=True)
class Budget:
    user_cap: float
    user_spent: float
    tool_cap: float
    tool_spent: float

    @property
    def user_left(self) -> float:
        return max(0.0, self.user_cap - self.user_spent)

    @property
    def tool_left(self) -> float:
        return max(0.0, self.tool_cap - self.tool_spent)

    @property
    def left(self) -> float:
        return min(self.user_left, self.tool_left)

    @property
    def warning(self) -> bool:
        return (self.user_cap > 0 and self.user_spent >= WARN_AT * self.user_cap) or \
               (self.tool_cap > 0 and self.tool_spent >= WARN_AT * self.tool_cap)

    def out(self) -> dict[str, Any]:
        r = lambda x: round(x, 2)  # noqa: E731
        return {"userCap": r(self.user_cap), "userSpent": r(self.user_spent), "toolCap": r(self.tool_cap),
                "toolSpent": r(self.tool_spent), "left": r(self.left), "warning": self.warning,
                "toolLeftOut": self.tool_left < MIN_RUN_BUDGET,
                "resetsAt": iso(next_reset())}


def budget(db: Session, tool: Tool, user: User, exclude_run: str | None = None) -> Budget:
    return Budget(user_cap(db, tool, user.id), spent(db, tool.id, user.id, exclude_run),
                  tool.tool_cap, spent(db, tool.id, None, exclude_run))


def budgets(db: Session, tools: dict[str, Tool], user: User, ids: set[str]) -> dict[str, Budget]:
    """Budgets for several tools in three queries (the tools list)."""
    since = month_start()
    mine: dict[str, float] = dict(db.execute(select(Run.skill_id, _spent_expr()).where(Run.user_id == user.id, Run.created_at >= since,
                                                                     Run.skill_id.in_(ids)).group_by(Run.skill_id)).tuples().all())
    total: dict[str, float] = dict(db.execute(select(Run.skill_id, _spent_expr()).where(Run.created_at >= since, Run.skill_id.in_(ids))
                            .group_by(Run.skill_id)).tuples().all())
    overrides = {c.tool_id: c.monthly_cap for c in db.scalars(select(SpendCap).where(SpendCap.user_id == user.id))}
    out = {}
    for i in ids:
        if i not in tools:
            continue
        cap = overrides.get(i, tools[i].per_user_cap)
        lower = _share_caps(db, tools[i]).get(user.team_id)
        out[i] = Budget(min(cap, lower) if lower is not None else cap, float(mine.get(i, 0.0)), tools[i].tool_cap,
                        float(total.get(i, 0.0)))
    return out


def refusal(tool: Tool, b: Budget) -> str | None:
    """Why a new run of this tool cannot start, or None."""
    reset = next_reset().astimezone(IST).strftime("%-d %B")
    if b.tool_left < MIN_RUN_BUDGET:
        return (f"{tool.name} has used its ${b.tool_cap:g} for this month. It starts again on {reset}. "
                f"Ask the {tool.owner_team or 'tool'} team's admins to raise the tool's cap.")
    if b.user_left < MIN_RUN_BUDGET:
        return (f"You have used your ${b.user_cap:g} on {tool.name} this month. It starts again on {reset}, or ask "
                "for more from the chat.")
    return None


def reserve(db: Session, tool: Tool, user: User, run: Run, per_run_limit: float) -> float:
    """Reserve this run's budget. Locks the tool's row (Postgres) so concurrent claims cannot both take the last
    dollars. Raises ValueError with the refusal message when nothing is left."""
    db.scalar(select(ToolRow).where(ToolRow.id == tool.id).with_for_update())
    b = budget(db, tool, user, exclude_run=run.id)
    reason = refusal(tool, b)
    if reason:
        raise ValueError(reason)
    amount = round(min(b.left, per_run_limit), 2)
    run.budget_reserved_usd = amount
    db.commit()
    return amount


# ---------- caps set by admins, and requests for more ----------

def set_user_cap(db: Session, actor: User, tool: Tool, user_id: int, cap: float | None, reason: str) -> dict[str, Any]:
    if db.get(User, user_id) is None:
        raise HTTPException(404, "No such person")
    row = db.get(SpendCap, (tool.id, user_id))
    old = row.monthly_cap if row else None
    if cap is None:
        if row is not None:
            db.delete(row)
    else:
        row = row or SpendCap(tool_id=tool.id, user_id=user_id, monthly_cap=cap)
        row.monthly_cap, row.set_by, row.reason, row.updated_at = cap, actor.id, reason[:300], now()
        db.merge(row)
    audit(db, "spend_cap_set", user_id=actor.id, skill_id=tool.id, target=str(user_id), outcome="ok",
          old=old, new=cap, reason=reason[:300])
    db.commit()
    return {"toolId": tool.id, "userId": user_id, "monthlyCap": cap, "default": tool.per_user_cap}


def request_more(db: Session, tool: Tool, user: User, amount: float, reason: str) -> dict[str, Any]:
    current = user_cap(db, tool, user.id)
    if amount <= current:
        raise HTTPException(400, f"Ask for more than your current ${current:g} a month.")
    pending = db.scalar(select(CapRequest).where(CapRequest.tool_id == tool.id, CapRequest.user_id == user.id,
                                                 CapRequest.status == "pending"))
    if pending is not None:
        pending.amount, pending.reason, pending.created_at = amount, reason[:300], now()
    else:
        pending = CapRequest(tool_id=tool.id, user_id=user.id, amount=amount, reason=reason[:300])
        db.add(pending)
    audit(db, "cap_requested", user_id=user.id, skill_id=tool.id, target=tool.name, outcome="pending",
          amount=amount)
    db.commit()
    return cap_request_out(pending, current)


def cap_request_out(r: CapRequest, current: float | None = None) -> dict[str, Any]:
    return {"id": r.id, "toolId": r.tool_id, "amount": r.amount, "reason": r.reason, "status": r.status,
            "createdAt": iso(r.created_at), "current": current,
            "user": {"id": r.user.id, "name": r.user.name, "email": r.user.email} if r.user else None}


def pending_requests(db: Session, tool: Tool) -> list[dict[str, Any]]:
    rows = db.scalars(select(CapRequest).where(CapRequest.tool_id == tool.id, CapRequest.status == "pending")
                      .order_by(CapRequest.created_at)).all()
    return [cap_request_out(r, user_cap(db, tool, r.user_id)) for r in rows]


def decide_request(db: Session, actor: User, tool: Tool, request_id: int, grant: bool,
                   amount: float | None) -> dict[str, Any]:
    r = db.get(CapRequest, request_id)
    if r is None or r.tool_id != tool.id or r.status != "pending":
        raise HTTPException(404, "No such pending request")
    r.status, r.decided_by = ("granted" if grant else "declined"), actor.id
    audit(db, "cap_request_decided", user_id=actor.id, skill_id=tool.id, target=str(r.user_id),
          outcome=r.status, amount=amount or r.amount)
    db.commit()
    if grant:
        set_user_cap(db, actor, tool, r.user_id, amount or r.amount, f"request {r.id}: {r.reason}")
    return cap_request_out(r)
