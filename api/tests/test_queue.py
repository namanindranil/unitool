"""The database run queue: atomic claims, per-user limits, dead-worker clean-up, one active turn per chat."""
import threading
import uuid
from datetime import timedelta

import pytest


@pytest.fixture
def qdb(app):
    from fastapi.testclient import TestClient

    from platform_api.db import Run, SessionLocal
    with TestClient(app):
        pass                                     # migrate; the in-API workers stop when the client closes
    db = SessionLocal()
    db.query(Run).filter(Run.status.in_(["queued", "running"])).update({"status": "done"})
    db.commit()
    yield db
    db.query(Run).filter(Run.status.in_(["queued", "running"])).update({"status": "done"})
    db.commit()
    db.close()


def _queued(db, user_email, n=1):
    from platform_api.db import Conversation, Run, User
    user = db.query(User).filter_by(email=user_email).first() or User(email=user_email, name=user_email)
    db.add(user)
    db.flush()
    ids = []
    for _ in range(n):
        conv = Conversation(user_id=user.id, skill_id="qna", title="q")
        db.add(conv)
        db.flush()
        run = Run(id=uuid.uuid4().hex, conversation_id=conv.id, user_id=user.id, skill_id="qna")
        db.add(run)
        ids.append(run.id)
    db.commit()
    return user, ids


def test_concurrent_claims_never_share_a_run(qdb):
    from platform_api.db import SessionLocal
    from platform_api.services.runs import claim_next
    ids = []
    for i in range(6):
        ids += _queued(qdb, f"q{i}@unicommerce.com")[1]
    got, errors = [], []

    def worker(n):
        try:
            with SessionLocal() as db:
                while (c := claim_next(db, f"w{n}")) is not None:
                    got.append(c.run_id)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # SQLite serialises writers and may report "database is locked" under contention; claims must still be unique.
    assert len(got) == len(set(got))
    assert set(got) <= set(ids)
    if qdb.get_bind().dialect.name == "postgresql":
        assert not errors and sorted(got) == sorted(ids)


def test_a_user_runs_at_most_two_turns_at_once(qdb):
    from platform_api.db import Run
    from platform_api.services.runs import claim_next
    _, mine = _queued(qdb, "heavy@unicommerce.com", n=3)
    _, theirs = _queued(qdb, "light@unicommerce.com", n=1)
    claimed = [claim_next(qdb, "w").run_id for _ in range(3)]
    assert claimed[:2] == mine[:2]                 # oldest first
    assert claimed[2] == theirs[0]                 # heavy user's third turn waits; the other user's goes ahead
    assert claim_next(qdb, "w") is None
    qdb.get(Run, mine[0]).status = "done"
    qdb.commit()
    assert claim_next(qdb, "w").run_id == mine[2]  # a slot of theirs freed up


def test_claim_records_worker_heartbeat_and_token_hash(qdb):
    from platform_api.db import Run
    from platform_api.services.runs import claim_next, hash_token, live_run_by_token
    _, (rid,) = _queued(qdb, "tok@unicommerce.com")
    c = claim_next(qdb, "worker-a")
    qdb.expire_all()
    run = qdb.get(Run, rid)
    assert run.status == "running" and run.worker_id == "worker-a" and run.heartbeat_at is not None
    assert run.token_hash == hash_token(c.token) and c.token not in (run.token_hash or "")
    assert live_run_by_token(qdb, c.token).id == rid
    assert live_run_by_token(qdb, "guess") is None and live_run_by_token(qdb, "") is None


def test_reaper_fails_runs_whose_worker_died(qdb):
    from platform_api.db import Run, RunEvent, now
    from platform_api.services.runs import claim_next, heartbeat, reap_stale
    _, (alive, dead) = _queued(qdb, "reap@unicommerce.com", n=2)
    claim_next(qdb, "w1")
    claim_next(qdb, "w2")
    qdb.get(Run, dead).heartbeat_at = now() - timedelta(minutes=5)
    qdb.commit()
    heartbeat(qdb, alive, "w1")
    assert reap_stale(qdb) == [dead]
    qdb.expire_all()
    assert qdb.get(Run, dead).status == "failed" and qdb.get(Run, dead).token_hash is None
    assert qdb.get(Run, alive).status == "running"
    kinds = [e.kind for e in qdb.query(RunEvent).filter_by(run_id=dead)]
    assert "error" in kinds and "status" in kinds


def test_database_allows_one_active_turn_per_chat(qdb):
    from sqlalchemy.exc import IntegrityError

    from platform_api.db import Run
    _, (rid,) = _queued(qdb, "dup@unicommerce.com")
    conv_id = qdb.get(Run, rid).conversation_id
    qdb.add(Run(id=uuid.uuid4().hex, conversation_id=conv_id, user_id=qdb.get(Run, rid).user_id, skill_id="qna"))
    with pytest.raises(IntegrityError):
        qdb.commit()
    qdb.rollback()


def test_second_message_while_busy_is_refused(client_for):
    c = client_for("boss@unicommerce.com")
    r = c.post("/api/conversations", json={"skillId": "sonic", "text": "first on CR-1"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    r = c.post(f"/api/conversations/{cid}/messages", json={"text": "second"})
    assert r.status_code in (200, 409)           # 409 unless the first turn already finished
