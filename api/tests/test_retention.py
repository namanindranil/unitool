"""Retention: chats lose their text after a while (usage kept), raw run logs go, old audit entries go."""
import os
import time
import uuid
from dataclasses import replace
from datetime import timedelta

import pytest

from tests.conftest import wait_run


def _settings(**kw):
    from platform_api.config import get_settings
    return replace(get_settings(), **kw)


def _age(cid, days):
    from platform_api.db import Conversation, SessionLocal, now
    with SessionLocal() as db:
        db.get(Conversation, cid).updated_at = now() - timedelta(days=days)
        db.commit()


def test_old_chats_lose_their_text_but_keep_their_usage(client_for, env):
    from platform_api import retention
    from platform_api.db import Conversation, Message, Run, RunEvent, SessionLocal
    c = client_for(f"ret-{uuid.uuid4().hex[:6]}@unicommerce.com")
    old = c.post("/api/conversations", json={"skillId": "qna", "text": "a secret question about tenant X"}).json()["id"]
    fresh = c.post("/api/conversations", json={"skillId": "qna", "text": "a recent question"}).json()["id"]
    wait_run(c, old)
    wait_run(c, fresh)
    _age(old, 200)
    folder = env / "data" / "conversations" / old
    assert folder.is_dir()
    s = _settings(retain_chats_days=180, retain_run_logs_days=0, retain_audit_days=0)
    with SessionLocal() as db:
        dry = retention.run(db, s, dry_run=True)
        assert dry.chats >= 1 and dry.messages >= 2 and folder.is_dir()          # a dry run deletes nothing
        report = retention.run(db, s)
        assert report.chats >= 1
        conv = db.get(Conversation, old)
        assert conv.purged_at and conv.title == "Chat removed after 180 days" and conv.archived
        assert db.query(Message).filter_by(conversation_id=old).count() == 0
        assert db.query(RunEvent).filter_by(conversation_id=old).count() == 0
        run = db.query(Run).filter_by(conversation_id=old).one()
        assert run.status == "done"                                                # usage and cost are kept
        assert db.query(Message).filter_by(conversation_id=fresh).count() >= 2     # recent chats are untouched
        assert retention.run(db, s).chats == 0                                     # already removed
    assert not folder.exists()
    assert c.get(f"/api/conversations/{old}").status_code == 404                   # archived, gone from the list
    assert old not in [x["id"] for x in c.get("/api/conversations").json()]


def test_chats_with_a_reply_in_progress_are_kept(client_for):
    from platform_api import retention
    from platform_api.db import Conversation, Run, SessionLocal
    c = client_for(f"busy-{uuid.uuid4().hex[:6]}@unicommerce.com")
    cid = c.post("/api/conversations", json={"skillId": "qna", "text": "hello"}).json()["id"]
    wait_run(c, cid)
    _age(cid, 400)
    with SessionLocal() as db:
        run = db.query(Run).filter_by(conversation_id=cid).one()
        run.status = "running"
        db.commit()
        try:
            retention.run(db, _settings(retain_chats_days=180, retain_run_logs_days=0, retain_audit_days=0))
            assert db.get(Conversation, cid).purged_at is None
        finally:
            run.status = "done"
            db.commit()


def test_old_run_logs_go_and_new_ones_stay(env):
    from platform_api import retention
    from platform_api.db import SessionLocal
    folder = env / "data" / "conversations" / f"logs-{uuid.uuid4().hex[:6]}"
    folder.mkdir(parents=True)
    old, new, keep = folder / "stream-1.jsonl", folder / "stderr-2.log", folder / "out.md"
    for f in (old, new, keep):
        f.write_text("x")
    month_ago = time.time() - 40 * 86400
    os.utime(old, (month_ago, month_ago))
    os.utime(keep, (month_ago, month_ago))
    with SessionLocal() as db:
        report = retention.run(db, _settings(retain_chats_days=0, retain_run_logs_days=30, retain_audit_days=0))
    assert report.run_logs >= 1 and not old.exists() and new.exists() and keep.exists()


def test_audit_is_kept_at_least_a_year(app):
    from platform_api import retention
    from platform_api.db import Audit, SessionLocal, now
    with SessionLocal() as db:
        ancient = Audit(action="test_ancient", at=now() - timedelta(days=800))
        young = Audit(action="test_young", at=now() - timedelta(days=200))
        db.add_all([ancient, young])
        db.commit()
        ids = (ancient.id, young.id)
        retention.run(db, _settings(retain_chats_days=0, retain_run_logs_days=0, retain_audit_days=30))
        db.expire_all()
        assert db.get(Audit, ids[0]) is None                  # past the one-year floor: deleted
        assert db.get(Audit, ids[1]) is not None              # 30 days was asked for, but a year is the floor
        assert db.query(Audit).filter_by(action="retention_run").count() >= 1


@pytest.mark.skipif(not os.environ.get("DATABASE_URL_FOR_TESTS"), reason="Postgres trigger")
def test_postgres_still_refuses_other_audit_deletes(app):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from platform_api.db import Audit, SessionLocal, now
    with SessionLocal() as db:
        old_row = Audit(action="test_pg_old", at=now() - timedelta(days=800))
        young_row = Audit(action="test_pg_young", at=now() - timedelta(days=10))
        db.add_all([old_row, young_row])
        db.commit()
        old_id, young_id = old_row.id, young_row.id
        delete = text("DELETE FROM audit WHERE id = :i")
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(delete, {"i": old_id})                  # old enough, but no opt-in: refused
        db.rollback()
        db.execute(text("SET LOCAL unitool.audit_retention = 'on'"))
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(delete, {"i": young_id})                # opted in, but younger than a year: refused
        db.rollback()
        db.execute(text("SET LOCAL unitool.audit_retention = 'on'"))
        db.execute(delete, {"i": old_id})                      # opted in and over a year old: allowed
        db.commit()
        db.expire_all()
        assert db.get(Audit, old_id) is None and db.get(Audit, young_id) is not None


def test_only_one_process_runs_it_per_day(app):
    from platform_api import retention
    from platform_api.db import Job, SessionLocal
    with SessionLocal() as db:
        job = db.get(Job, retention.JOB)
        if job is not None:
            job.last_run_at = None
            db.commit()
        assert retention.claim(db) is True
        assert retention.claim(db) is False
        assert retention.main(["--dry-run"]) == 0


def test_runs_are_audited_by_chat_id_not_title(client_for):
    c = client_for(f"aud-{uuid.uuid4().hex[:6]}@unicommerce.com")
    boss = client_for("boss@unicommerce.com")
    cid = c.post("/api/conversations", json={"skillId": "qna", "text": "a private question"}).json()["id"]
    wait_run(c, cid)
    entries = [a for a in boss.get("/api/admin/audit").json() if a["action"] in ("run_started", "run_finished")]
    assert any(a["target"] == cid for a in entries)
    assert not any("private question" in a["target"] for a in entries)
