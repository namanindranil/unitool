"""Code changes for CR solutioning: a working copy per chat, cr/ branches, commits as the person, pushes only after
they approve; facts only the person stated are saved once they confirm."""
import json
import subprocess
import uuid
from dataclasses import replace
from pathlib import Path

import pytest

from tests.conftest import wait_run

GIT = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]


def _git(cwd, *args):
    return subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def origin_and_clone(tmp_path):
    """A bare origin with a production branch, and a shallow single-branch clone like the platform's."""
    seed, origin, clone = tmp_path / "seed", tmp_path / "origin.git", tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "-b", "production", str(seed)], check=True)
    (seed / "Report.java").write_text("class Report {}\n")
    _git(seed, "add", ".")
    _git(seed, "commit", "-qm", "init")
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", "--depth", "1", "-b", "production", f"file://{origin}", str(clone)], check=True)
    from platform_api.repos import Repo
    return origin, Repo(name="uniware", url=str(origin), branch="production", path=clone, refresh_minutes=10)


def _settings(tmp_path):
    from platform_api.config import get_settings
    return replace(get_settings(), data_dir=tmp_path / "data")


def test_branch_edit_commit_and_push_the_approved_commit_only(env, tmp_path, origin_and_clone):
    from platform_api.services import code_workspace as ws
    origin, repo = origin_and_clone
    s = _settings(tmp_path)
    res = ws.start_branch(s, repo, "chat1", "cr/CR-5968-ageing-buckets")
    path = Path(res["path"])
    assert res["branch"] == "cr/CR-5968-ageing-buckets" and path == ws.folder(s, "chat1", "uniware")
    assert _git(repo.path, "rev-parse", "--abbrev-ref", "HEAD") == "production"      # the shared clone is untouched
    (path / "Report.java").write_text("class Report { int bucket; }\n")
    out = ws.commit(path, "CR-5968: add ageing bucket", [], ("Asha Rao", "asha@unicommerce.com"))
    assert _git(path, "log", "-1", "--format=%an <%ae>") == "Asha Rao <asha@unicommerce.com>"
    with pytest.raises(ws.GitError, match="Nothing to commit"):
        ws.commit(path, "again", [], ("Asha Rao", "asha@unicommerce.com"))
    sha = out["head"]
    (path / "extra.txt").write_text("later\n")
    ws.commit(path, "CR-5968: later change", [], ("Asha Rao", "asha@unicommerce.com"))
    with pytest.raises(ws.GitError, match="changed after the push was requested"):
        ws.push(path, "cr/CR-5968-ageing-buckets", sha)                   # only what was approved
    head = _git(path, "rev-parse", "HEAD")
    pushed = ws.push(path, "cr/CR-5968-ageing-buckets", head)
    assert pushed["sha"] == head
    assert _git(origin, "rev-parse", "refs/heads/cr/CR-5968-ageing-buckets") == head
    assert _git(origin, "rev-parse", "refs/heads/production") != head          # production never moves


def test_branch_names_and_switching_are_checked(env, tmp_path, origin_and_clone):
    from fastapi import HTTPException

    from platform_api.services import code_workspace as ws
    origin, repo = origin_and_clone
    s = _settings(tmp_path)
    for bad in ("production", "main", "feature/x", "cr/../production", "cr/x.lock", "cr/", "cr/a b", "-cr/x"):
        with pytest.raises(HTTPException):
            ws.start_branch(s, repo, "chat2", bad)
    res = ws.start_branch(s, repo, "chat2", "cr/CR-1-one")
    path = Path(res["path"])
    (path / "Report.java").write_text("changed\n")
    with pytest.raises(ws.GitError, match="uncommitted"):
        ws.start_branch(s, repo, "chat2", "cr/CR-1-two")
    ws.commit(path, "CR-1: change", ["Report.java"], ("A", "a@unicommerce.com"))
    ws.start_branch(s, repo, "chat2", "cr/CR-1-two")
    assert ws.switch(s, repo, "chat2", "cr/CR-1-one")["branch"] == "cr/CR-1-one"
    with pytest.raises(HTTPException):
        ws.commit(path, "x", ["../../outside.txt"], ("A", "a@unicommerce.com"))
    # each chat has its own copy
    other = ws.start_branch(s, repo, "chat3", "cr/CR-2-x")
    assert other["path"] != res["path"]


def test_only_code_change_tools_get_git_and_edits_in_their_copy(env):
    from platform_api import runner
    from platform_api.config import get_settings
    from platform_api.tools import Tool
    base = dict(id="t", name="T", mark="T", description="", skills=(), files_dir=Path("."), repos=("uniware",),
                mcp_servers=(), mcp_tools=(), atlassian_read=False, attachments=False, proposals=())
    for code_changes in (False, True):
        cmd = runner.command(Tool(**base, code_changes=code_changes), get_settings(), "p", "sys", "mcp", [], None)
        allowed = cmd[cmd.index("--allowedTools") + 1].split(",")
        blocked = cmd[cmd.index("--disallowedTools") + 1].split(",")
        assert ("mcp__platform__git_request_push" in allowed) is code_changes
        assert ("mcp__platform__git_request_push" in blocked) is not code_changes
        assert ("Write(./code/**)" in allowed) is code_changes
        assert "Bash" in blocked                                            # still no shell


def _live_run(client, tool_id, text="Run on CR-1"):
    from platform_api.db import Run, SessionLocal
    from platform_api.services.runs import hash_token
    cid = client.post("/api/conversations", json={"skillId": tool_id, "text": text}).json()["id"]
    wait_run(client, cid)
    token = f"tok-{uuid.uuid4().hex}"
    with SessionLocal() as db:
        run = db.query(Run).filter_by(conversation_id=cid).one()
        run.status, run.token_hash = "running", hash_token(token)
        db.commit()
        return cid, run.id, {"X-Run-Token": token}


def _end(run_id):
    from platform_api.db import Run, SessionLocal
    with SessionLocal() as db:
        db.get(Run, run_id).status = "done"
        db.commit()


def test_cr_solutioning_branches_commits_and_pushes_after_approval(client_for, env):
    from fastapi.testclient import TestClient

    from platform_api.main import app
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"dev-{uuid.uuid4().hex[:6]}@unicommerce.com", "Dev Person")
    tech = next(t for t in boss.get("/api/admin/teams").json() if t["name"] == "Tech")
    boss.patch(f"/api/admin/users/{c.get('/api/me').json()['id']}", json={"teamId": tech["id"]})
    cid, run_id, h = _live_run(c, "sonic")
    branch = f"cr/CR-1-{uuid.uuid4().hex[:6]}"
    try:
        with TestClient(app) as api:
            assert api.post("/internal/git/start", headers={"X-Run-Token": "nope"},
                            json={"repo": "uniware", "branch": branch}).status_code == 403
            assert api.post("/internal/git/start", headers=h, json={"repo": "other", "branch": branch}).status_code == 400
            assert api.post("/internal/git/start", headers=h, json={"repo": "uniware", "branch": "production"}
                            ).status_code == 400
            text = api.post("/internal/git/start", headers=h, json={"repo": "uniware", "branch": branch}).json()["text"]
            assert f"Branch: {branch}" in text
            work = env / "data" / "conversations" / cid / "code" / "uniware"
            (work / "A.java").write_text("class A { int x; }\n")
            assert "A.java" in api.post("/internal/git/diff", headers=h, json={"repo": "uniware"}).json()["text"]
            r = api.post("/internal/git/request-push", headers=h, json={"repo": "uniware"})
            assert r.status_code == 409 and "uncommitted" in r.json()["detail"]
            assert "Committed" in api.post("/internal/git/commit", headers=h,
                                           json={"repo": "uniware", "message": "CR-1: add x"}).json()["text"]
            assert "waiting" in api.post("/internal/git/request-push", headers=h, json={"repo": "uniware"}).json()["text"]
    finally:
        _end(run_id)
    conv = c.get(f"/api/conversations/{cid}").json()
    push = next(p for p in conv["proposals"] if p["kind"] == "git_push")
    assert push["status"] == "pending" and branch in push["body"] and "CR-1: add x" in push["body"]
    out = c.post(f"/api/proposals/{push['id']}/approve", json={}).json()
    assert out["status"] == "posted" and out["result"]["branch"] == branch
    origin = env / "origin"
    assert subprocess.run(["git", "-C", str(origin), "rev-parse", f"refs/heads/{branch}"], capture_output=True,
                          text=True).stdout.strip() == out["result"]["sha"]
    log = subprocess.run(["git", "-C", str(origin), "log", "-1", "--format=%an", branch], capture_output=True,
                         text=True).stdout.strip()
    assert log == "Dev Person"


def test_tools_without_code_changes_get_no_git(client_for):
    from fastapi.testclient import TestClient

    from platform_api.main import app
    c = client_for(f"qna-{uuid.uuid4().hex[:6]}@unicommerce.com")
    cid, run_id, h = _live_run(c, "qna", "hello")
    try:
        with TestClient(app) as api:
            r = api.post("/internal/git/start", headers=h, json={"repo": "uniware", "branch": "cr/CR-1-x"})
            assert r.status_code == 403 and "not allowed to change code" in r.json()["detail"]
    finally:
        _end(run_id)


def test_facts_the_user_stated_are_saved_only_once_they_confirm(client_for, monkeypatch):
    from fastapi.testclient import TestClient

    from platform_api import runner
    from platform_api.db import KbFact, SessionLocal
    from platform_api.main import app
    monkeypatch.setattr(runner, "catalog_server_names", lambda: ["ECloud1", "ECloud2"])
    from platform_api.routers import internal as internal_router
    monkeypatch.setattr(internal_router, "catalog_server_names", lambda: ["ECloud1", "ECloud2"])
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"pm-{uuid.uuid4().hex[:6]}@unicommerce.com")
    tech = next(t for t in boss.get("/api/admin/teams").json() if t["name"] == "Tech")
    boss.patch(f"/api/admin/users/{c.get('/api/me').json()['id']}", json={"teamId": tech["id"]})
    tenant = f"examplebrand{uuid.uuid4().hex[:4]}"
    cid, run_id, h = _live_run(c, "sonic")
    try:
        with TestClient(app) as api:
            r = api.post("/internal/kb/propose", headers=h, json={"note_type": "tenant", "note_title": tenant,
                                                                   "tenant": tenant, "server": "ECloud1",
                                                                   "source": "user"}).json()
            assert r["status"] == "pending"
            r = api.post("/internal/kb/propose", headers=h, json={"note_type": "tenant", "note_title": tenant,
                                                                   "tenant": tenant, "server": "ECloud2",
                                                                   "source": "user"}).json()
            assert r["status"] == "pending"
    finally:
        _end(run_id)
    with SessionLocal() as db:
        assert db.query(KbFact).filter(KbFact.source_type == "user", KbFact.text.like("Server:%")).filter(
            KbFact.source_ref.like(f"%{cid}%")).count() == 0                  # nothing saved before confirming
    cards = [p for p in c.get(f"/api/conversations/{cid}").json()["proposals"] if p["kind"] == "kb_fact"]
    assert len(cards) == 2 and json.loads(cards[0]["body"])["server"] == "ECloud1"
    saved = c.post(f"/api/proposals/{cards[0]['id']}/approve", json={}).json()
    assert saved["status"] == "posted"
    assert c.post(f"/api/proposals/{cards[1]['id']}/discard").json()["status"] == "discarded"
    with SessionLocal() as db:
        facts = db.query(KbFact).filter(KbFact.source_ref.like(f"%{cid}%")).all()
        assert [(f.text, f.source_type) for f in facts] == [("Server: ECloud1", "user")]
        assert "stated by" in facts[0].source_ref


def test_pushes_link_to_githubs_compare_page():
    from platform_api.services.code_workspace import compare_url
    assert compare_url("git@github.com:devops-unicommerce/Uniware.git", "production", "cr/CR-5968-x") == \
        "https://github.com/devops-unicommerce/Uniware/compare/production...cr/CR-5968-x"
    assert compare_url("https://github.com/devops-unicommerce/Uniware", "production", "cr/a") == \
        "https://github.com/devops-unicommerce/Uniware/compare/production...cr/a"
    assert compare_url("/srv/git/origin.git", "production", "cr/a") == ""          # not GitHub: no link
