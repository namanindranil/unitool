"""Git for runs of tools allowed to change code. Authorised by the run's own token: the run must be live, its tool must
have code_changes, and the repository must be one of the tool's. Unitool runs the git commands (services.code_workspace);
pushing is only ever a request the person approves in the chat."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from platform_api.config import get_settings
from platform_api.db import Conversation, Proposal, RunEvent, User, audit
from platform_api.deps import get_db
from platform_api.repos import Repo
from platform_api.services import code_workspace as ws
from platform_api.services import runs

router = APIRouter(prefix="/internal/git", include_in_schema=False)


class GitIn(BaseModel):
    repo: str = Field(max_length=60)
    branch: str = Field(default="", max_length=120)
    base: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=5000)
    files: list[str] = Field(default_factory=list, max_length=200)
    committed: bool = False


@dataclass(frozen=True)
class GitCtx:
    run_id: str
    conversation_id: str
    user: User
    repo: Repo
    tool_id: str


def git_context(body: GitIn, request: Request, db: Session = Depends(get_db)) -> GitCtx:
    run = runs.live_run_by_token(db, request.headers.get("X-Run-Token", ""))
    tool = request.app.state.registry.get(db).get(run.skill_id) if run else None
    user = db.get(User, run.user_id) if run else None
    if run is None or tool is None or user is None:
        raise HTTPException(403, "Not a live run")
    if not tool.code_changes:
        raise HTTPException(403, f"{tool.name} is not allowed to change code")
    if body.repo not in tool.repos or body.repo not in request.app.state.repos:
        raise HTTPException(400, f"Not one of this tool's repositories: {', '.join(tool.repos) or 'none'}")
    return GitCtx(run.id, run.conversation_id, user, request.app.state.repos[body.repo], tool.id)


def _text(res: dict) -> dict:
    lines = [f"Working copy: {res['path']}", f"Branch: {res['branch']} (from {res['base']}), head {res['head'][:10]}",
             "Commits on the branch: " + ("; ".join(res["commits"]) or "none"),
             "Uncommitted changes: " + ("; ".join(res["changes"]) or "none")]
    return {"text": "\n".join(lines)}


def _run(fn, *args):
    try:
        return fn(*args)
    except ws.GitError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/start")
def start(body: GitIn, request: Request, ctx: GitCtx = Depends(git_context), db: Session = Depends(get_db)) -> dict:
    res = _run(ws.start_branch, get_settings(), ctx.repo, ctx.conversation_id, body.branch, body.base)
    audit(db, "git_branch_started", user_id=ctx.user.id, skill_id=ctx.tool_id, target=res["branch"], outcome="ok",
          repo=ctx.repo.name, run=ctx.run_id)
    db.commit()
    return _text(res)


@router.post("/switch")
def switch(body: GitIn, request: Request, ctx: GitCtx = Depends(git_context)) -> dict:
    return _text(_run(ws.switch, get_settings(), ctx.repo, ctx.conversation_id, body.branch))


@router.post("/status")
def status(body: GitIn, request: Request, ctx: GitCtx = Depends(git_context)) -> dict:
    path = _run(ws._existing, get_settings(), ctx.repo, ctx.conversation_id)
    return _text(_run(ws.status, path, ctx.repo.branch))


@router.post("/diff")
def diff(body: GitIn, request: Request, ctx: GitCtx = Depends(git_context)) -> dict:
    path = _run(ws._existing, get_settings(), ctx.repo, ctx.conversation_id)
    return {"text": _run(ws.diff, path, ctx.repo.branch, body.committed) or "No changes."}


@router.post("/commit")
def commit(body: GitIn, request: Request, ctx: GitCtx = Depends(git_context), db: Session = Depends(get_db)) -> dict:
    path = _run(ws._existing, get_settings(), ctx.repo, ctx.conversation_id)
    res = _run(ws.commit, path, body.message, body.files, (ctx.user.name or ctx.user.email, ctx.user.email))
    audit(db, "git_committed", user_id=ctx.user.id, skill_id=ctx.tool_id, target=res["branch"], outcome="ok",
          repo=ctx.repo.name, sha=res["head"], run=ctx.run_id)
    db.commit()
    return {"text": f"Committed on {res['branch']}: {res['commit']}"}


@router.post("/request-push")
def request_push(body: GitIn, request: Request, ctx: GitCtx = Depends(git_context),
                 db: Session = Depends(get_db)) -> dict:
    """A push waits for the person's approval in the chat, like a Jira comment."""
    path = _run(ws._existing, get_settings(), ctx.repo, ctx.conversation_id)
    res = _run(ws.status, path, ctx.repo.branch)
    if res["changes"]:
        raise HTTPException(409, "There are uncommitted changes: commit them first.")
    if not res["commits"]:
        raise HTTPException(409, f"{res['branch']} has no commits beyond {ctx.repo.branch} to push.")
    stat = _run(ws.git, path, "diff", "--stat", f"origin/{ctx.repo.branch}...HEAD")
    summary = (f"Push branch {res['branch']} of {ctx.repo.name} (from {ctx.repo.branch}), head {res['head'][:10]}\n\n"
               "Commits:\n" + "\n".join(f"- {c}" for c in res["commits"]) + "\n\nFiles:\n" + stat.strip())
    conv = db.get(Conversation, ctx.conversation_id)
    assert conv is not None
    p = Proposal(conversation_id=conv.id, run_id=ctx.run_id, user_id=ctx.user.id, kind="git_push",
                 target=ctx.repo.name[:40], body=summary,
                 result={"repo": ctx.repo.name, "branch": res["branch"], "sha": res["head"], "base": ctx.repo.branch})
    db.add(p)
    db.flush()
    db.add(RunEvent(run_id=ctx.run_id, conversation_id=conv.id, kind="proposal",
                    payload={"id": p.id, "kind": "git_push", "target": p.target, "status": "pending"}))
    audit(db, "git_push_requested", user_id=ctx.user.id, skill_id=ctx.tool_id, target=res["branch"],
          outcome="pending", repo=ctx.repo.name, sha=res["head"], proposal=p.id)
    db.commit()
    return {"text": f"Push of {res['branch']} is waiting for {ctx.user.name or 'the user'} to approve it in the chat. "
                    "Do not request it again; tell the user it is waiting."}
