"""The run queue, kept in the database so any number of API and worker processes share it.

A turn is a row in `runs`. The API inserts it as `queued`; a worker claims it atomically (Postgres: FOR UPDATE SKIP
LOCKED, so two workers never take the same run), marks it `running`, sends a heartbeat while it runs, and records
the result. A worker that dies leaves a run whose heartbeat goes stale; any worker's reaper then marks it failed.

The database also enforces one active turn per chat (a partial unique index), so two quick clicks cannot start two
turns, whichever API container they reach.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from sqlalchemy import DateTime, bindparam, func, select, text, update
from sqlalchemy.orm import Session

from platform_api.db import Run, RunEvent, now

PER_USER_RUNNING_LIMIT = 2          # a user's further turns wait in the queue
HEARTBEAT_EVERY_S = 15
STALE_AFTER_S = 120                 # no heartbeat for this long: the worker is gone


class RunQueue(Protocol):
    def submit(self, run_id: str, conversation_id: str) -> bool:
        """Called after the queued run is committed. False if it cannot be queued."""

    def is_busy(self, conversation_id: str) -> bool:
        """True while the conversation has a run queued or in progress."""


class DbRunQueue:
    """The queue is the runs table itself: submitting needs no extra step, workers poll for queued rows. Workers in
    the same process are woken at once; workers elsewhere find the run on their next poll (within a second)."""

    def __init__(self, session_factory) -> None:
        self._sessions = session_factory
        self.wake = threading.Event()

    def submit(self, run_id: str, conversation_id: str) -> bool:
        self.wake.set()
        return True

    def is_busy(self, conversation_id: str) -> bool:
        """For callers without a database session of their own (the event stream). Code that already holds a
        session must call runs.is_busy(db, ...) instead, so a request never holds one connection while waiting for
        another (which starves the pool under load)."""
        with self._sessions() as db:
            return is_busy(db, conversation_id)


def is_busy(db: Session, conversation_id: str) -> bool:
    return bool(db.scalar(select(func.count()).select_from(Run).where(
        Run.conversation_id == conversation_id, Run.status.in_(["queued", "running"]))))


@dataclass(frozen=True)
class Claimed:
    run_id: str
    token: str                       # plain run token, handed only to this run's process


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# Two complete statements (no string building). The inner SELECT picks the oldest queued run whose user is below
# their running limit; the outer UPDATE takes it only if it is still queued.
# Postgres: FOR UPDATE SKIP LOCKED lets many workers claim at once without ever taking the same run.
_CLAIM_POSTGRES = (
    "UPDATE runs SET status = 'running', started_at = :now, heartbeat_at = :now, worker_id = :w, token_hash = :h "
    "WHERE status = 'queued' AND id = (SELECT id FROM runs WHERE status = 'queued' AND user_id NOT IN ("
    "SELECT user_id FROM runs WHERE status = 'running' GROUP BY user_id HAVING count(*) >= :lim) "
    "ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id")
# SQLite: one writer at a time, so the single UPDATE statement is already atomic.
_CLAIM_SQLITE = (
    "UPDATE runs SET status = 'running', started_at = :now, heartbeat_at = :now, worker_id = :w, token_hash = :h "
    "WHERE status = 'queued' AND id = (SELECT id FROM runs WHERE status = 'queued' AND user_id NOT IN ("
    "SELECT user_id FROM runs WHERE status = 'running' GROUP BY user_id HAVING count(*) >= :lim) "
    "ORDER BY created_at LIMIT 1) RETURNING id")


def claim_next(db: Session, worker_id: str, per_user_limit: int = PER_USER_RUNNING_LIMIT) -> Claimed | None:
    """Atomically take the oldest queued run whose user is under their running limit."""
    token = secrets.token_urlsafe(32)
    params = {"w": worker_id, "now": now(), "h": hash_token(token), "lim": per_user_limit}
    sql = _CLAIM_POSTGRES if db.get_bind().dialect.name == "postgresql" else _CLAIM_SQLITE
    # Typed bind so SQLAlchemy converts the timestamp (Python 3.12 deprecates sqlite3's default datetime adapter).
    stmt = text(sql).bindparams(bindparam("now", type_=DateTime(timezone=True)))
    row = db.execute(stmt, params).first()
    db.commit()
    return Claimed(run_id=row[0], token=token) if row else None


def heartbeat(db: Session, run_id: str, worker_id: str) -> None:
    db.execute(update(Run).where(Run.id == run_id, Run.worker_id == worker_id, Run.status == "running")
               .values(heartbeat_at=now()))
    db.commit()


def reap_stale(db: Session, stale_after_s: int = STALE_AFTER_S) -> list[str]:
    """Fail runs whose worker stopped sending heartbeats (crashed, killed, or host lost)."""
    cutoff = now() - timedelta(seconds=stale_after_s)
    stale = db.scalars(select(Run).where(Run.status == "running", Run.heartbeat_at < cutoff)).all()
    for run in stale:
        run.status, run.error, run.finished_at, run.token_hash = "failed", "the worker running this turn stopped", \
            now(), None
        db.add(RunEvent(run_id=run.id, conversation_id=run.conversation_id, kind="error",
                        payload={"text": "This turn was interrupted. Send your message again."}))
        db.add(RunEvent(run_id=run.id, conversation_id=run.conversation_id, kind="status", payload={"status": "failed"}))
    db.commit()
    return [r.id for r in stale]


def live_run_by_token(db: Session, token: str) -> Run | None:
    if not token:
        return None
    return db.scalar(select(Run).where(Run.token_hash == hash_token(token), Run.status == "running"))
