"""Retention: what Unitool deletes on its own, once a day.

| Setting               | Default | What goes                                                                      |
|-----------------------|---------|--------------------------------------------------------------------------------|
| RETAIN_CHATS_DAYS     | 180     | A chat untouched this long loses its text: messages, steps, Jira drafts, files  |
|                       |         | and the run folder (Claude's own transcript). Its title is replaced; its usage  |
|                       |         | and cost stay, so reports and caps keep working.                                |
| RETAIN_RUN_LOGS_DAYS  | 30      | Raw run logs (stream-*.jsonl, stderr-*.log) in chats that are still kept        |
| RETAIN_AUDIT_DAYS     | 730     | Audit entries. Never younger than a year, whatever is set (the database refuses) |

0 keeps that kind of data forever. Chats with a reply in progress are never touched. Every run is audited with its
counts. Run it by hand with:

    cd api && .venv/bin/python -m platform_api.retention            # or --dry-run to only count
"""
from __future__ import annotations

import argparse
import logging
import shutil
import sys
import threading
import time
from dataclasses import asdict, dataclass
from datetime import timedelta

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import Audit, Conversation, Job, Message, Proposal, Run, RunEvent, audit, now

log = logging.getLogger("platform.retention")

JOB = "retention"
EVERY = timedelta(hours=20)            # at most once a day, whichever process gets there first
MIN_AUDIT_DAYS = 365
PURGED_TITLE = "Chat removed after {days} days"
RUN_LOGS = ("stream-*.jsonl", "stderr-*.log")


@dataclass
class Report:
    chats: int = 0
    messages: int = 0
    files: int = 0
    run_logs: int = 0
    audit: int = 0
    dry_run: bool = False


def run(db: Session, s: Settings, dry_run: bool = False) -> Report:
    report = Report(dry_run=dry_run)
    _chats(db, s, report)
    _run_logs(db, s, report)
    _audit(db, s, report)
    if not dry_run:
        audit(db, "retention_run", outcome="ok", **{k: v for k, v in asdict(report).items() if k != "dry_run"})
        db.commit()
    return report


def _chats(db: Session, s: Settings, report: Report) -> None:
    if s.retain_chats_days <= 0:
        return
    cutoff = now() - timedelta(days=s.retain_chats_days)
    busy = select(Run.conversation_id).where(Run.status.in_(("queued", "running")))
    old = db.scalars(select(Conversation).where(Conversation.updated_at < cutoff, Conversation.purged_at.is_(None),
                                                Conversation.id.not_in(busy)).limit(500)).all()
    for conv in old:
        report.chats += 1
        report.messages += db.query(Message).filter(Message.conversation_id == conv.id).count()
        folder = s.data_dir / "conversations" / conv.id
        if folder.is_dir():
            report.files += sum(1 for p in folder.rglob("*") if p.is_file())
        if report.dry_run:
            continue
        db.execute(delete(Message).where(Message.conversation_id == conv.id))
        db.execute(delete(RunEvent).where(RunEvent.conversation_id == conv.id))
        db.execute(delete(Proposal).where(Proposal.conversation_id == conv.id))
        db.execute(update(Run).where(Run.conversation_id == conv.id).values(error=""))
        conv.title = PURGED_TITLE.format(days=s.retain_chats_days)
        conv.claude_session_id, conv.archived, conv.purged_at = None, True, now()
        db.commit()
        shutil.rmtree(folder, ignore_errors=True)


def _run_logs(db: Session, s: Settings, report: Report) -> None:
    if s.retain_run_logs_days <= 0:
        return
    root = s.data_dir / "conversations"
    if not root.is_dir():
        return
    cutoff = time.time() - s.retain_run_logs_days * 86400
    for pattern in RUN_LOGS:
        for path in root.glob(f"*/{pattern}"):
            try:
                if path.stat().st_mtime < cutoff:
                    report.run_logs += 1
                    if not report.dry_run:
                        path.unlink()
            except FileNotFoundError:
                continue


def _audit(db: Session, s: Settings, report: Report) -> None:
    if s.retain_audit_days <= 0:
        return
    days = max(s.retain_audit_days, MIN_AUDIT_DAYS)
    cutoff = now() - timedelta(days=days)
    report.audit = db.query(Audit).filter(Audit.at < cutoff).count()
    if report.dry_run or not report.audit:
        return
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET LOCAL unitool.audit_retention = 'on'"))     # this transaction only
    db.execute(delete(Audit).where(Audit.at < cutoff))
    db.commit()


# ---------- once a day, in whichever process claims it ----------

def claim(db: Session) -> bool:
    """Atomically take today's run. True for exactly one caller per period, across processes and hosts."""
    if db.get(Job, JOB) is None:
        db.add(Job(name=JOB, last_run_at=None, last_result={}))
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - another process inserted it first
            db.rollback()
    res = db.execute(update(Job).where(Job.name == JOB, (Job.last_run_at.is_(None)) |
                                       (Job.last_run_at < now() - EVERY)).values(last_run_at=now()))
    db.commit()
    return bool(getattr(res, "rowcount", 0))


def start_daily(s: Settings, session_factory, stop: threading.Event, check_every_s: float = 3600) -> threading.Thread:
    """Check every hour; run when this process claims the day's run."""
    def loop() -> None:
        while not stop.is_set():
            try:
                with session_factory() as db:
                    if claim(db):
                        report = run(db, s)
                        db.merge(Job(name=JOB, last_run_at=now(), last_result=asdict(report)))
                        db.commit()
                        log.info("retention: %s", asdict(report))
            except Exception:  # noqa: BLE001 - a failed run is retried next period; it must not stop the app
                log.exception("retention run failed")
            stop.wait(check_every_s)
    t = threading.Thread(target=loop, name="retention", daemon=True)
    t.start()
    return t


def main(argv: list[str] | None = None) -> int:
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal, init_db
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="count what would go, delete nothing")
    args = ap.parse_args(argv)
    s = get_settings()
    init_db(s.database_url, migrate=s.migrate_on_start)
    with SessionLocal() as db:
        report = run(db, s, dry_run=args.dry_run)
    print(("Would remove: " if args.dry_run else "Removed: ") +
          f"{report.chats} chats ({report.messages} messages, {report.files} files), {report.run_logs} run logs, "
          f"{report.audit} audit entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
