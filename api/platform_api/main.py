"""Unitool platform API. Run: uvicorn platform_api.main:app --port 8000 (see ../../run-local.sh)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from datetime import timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from platform_api import jira as jira_api
from platform_api import kapture as kapture_api
from platform_api import knowledge as kb
from platform_api import rbac
from platform_api.auth import router as auth_router
from platform_api.config import get_settings
from platform_api.db import (
    AccessRequest,
    Audit,
    Conversation,
    JiraCredential,
    KaptureCredential,
    Message,
    Proposal,
    Role,
    RoleSkill,
    Run,
    RunEvent,
    SessionLocal,
    ToolSetting,
    ToolSettingChange,
    User,
    UserSkill,
    audit,
    init_db,
    now,
)
from platform_api.observability import RequestContextMiddleware, configure_logging, request_id_var
from platform_api.ratelimit import RateLimitMiddleware, make_limiter
from platform_api.rbac import allowed_skill_ids, current_user, get_db, require_admin, require_skill
from platform_api.repos import load_repos
from platform_api.repos import status as repo_status
from platform_api.routers import health
from platform_api.runner import title_from
from platform_api.security import Vault
from platform_api.tools import MODEL_IDS, MODEL_OPTIONS, load_tools
from platform_api.web_security import CsrfMiddleware, SecurityHeadersMiddleware, file_response_headers
from platform_api.worker import RUN_TOKENS, Worker

S = get_settings()
S.validate()
configure_logging(S.log_level, S.log_format)
log = logging.getLogger("platform.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    S.data_dir.mkdir(parents=True, exist_ok=True)
    init_db(S.database_url)
    app.state.skills = load_tools(S)
    rbac.EVERYONE.clear()
    rbac.EVERYONE.update(t.id for t in app.state.skills.values() if t.everyone)
    app.state.repos = load_repos(S)
    app.state.vault = Vault(S.enc_key)
    app.state.worker = Worker(S, app.state.skills, app.state.repos)
    app.state.worker.start()
    _recover_interrupted_runs()
    db = SessionLocal()
    kb.ensure_index(db)
    db.close()
    yield


def _recover_interrupted_runs() -> None:
    db = SessionLocal()
    for run in db.scalars(select(Run).where(Run.status.in_(["queued", "running"]))):
        run.status, run.error, run.finished_at = "failed", "the platform restarted during this run", now()
        db.add(RunEvent(run_id=run.id, conversation_id=run.conversation_id, kind="status", payload={"status": "failed"}))
    db.commit()
    db.close()


app = FastAPI(title="Unitool", lifespan=lifespan)
_HTTPS = S.base_url.startswith("https://")
LIMITER = make_limiter(S.redis_url)
app.state.limiter = LIMITER
# Middleware runs outermost-last-added. From the outside in: request ID and access log, security headers, session
# cookie, rate limits (need the session to count per user), CSRF check (needs the session token).
app.add_middleware(CsrfMiddleware, secure=_HTTPS)
app.add_middleware(RateLimitMiddleware, limiter=LIMITER)
app.add_middleware(SessionMiddleware, secret_key=S.secret_key, session_cookie="us_session", same_site="lax",
                   https_only=_HTTPS, max_age=S.session_hours * 3600)
app.add_middleware(SecurityHeadersMiddleware, hsts=_HTTPS)
app.include_router(health.router)
app.include_router(auth_router)
# Added last so it is the outermost layer: every request, including errors, gets a request ID and an access log.
app.add_middleware(RequestContextMiddleware)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    """Log the full error once, with the request ID, and give the user only the ID to quote."""
    # Starlette runs this handler outside RequestContextMiddleware, so read the ID it stored on the request.
    rid = getattr(request.state, "request_id", None) or request_id_var.get()
    log.error("unhandled error on %s %s", request.method, request.url.path, exc_info=exc, extra={"request_id": rid})
    return JSONResponse({"detail": "Something went wrong on our side. Quote this ID if you report it.",
                         "requestId": rid}, status_code=500, headers={"X-Request-ID": rid})


# ---------- helpers ----------

def _iso(dt):
    """SQLite drops timezone info on read; every timestamp is stored in UTC, so label it as UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _user_out(u: User, skills: dict) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "picture": u.picture, "isAdmin": u.is_admin,
            "disabled": u.disabled, "role": {"id": u.role.id, "name": u.role.name} if u.role else None,
            "skills": allowed_skill_ids(u, list(skills)), "extraSkills": [x.skill_id for x in u.extra_skills],
            "lastSeenAt": _iso(u.last_seen_at), "createdAt": _iso(u.created_at)}


def _own_conversation(db: Session, user: User, cid: str) -> Conversation:
    conv = db.get(Conversation, cid)
    if conv is None or conv.user_id != user.id or conv.archived:
        raise HTTPException(404, "Conversation not found")
    return conv


def _proposal_out(p: Proposal) -> dict:
    return {"id": p.id, "runId": p.run_id, "kind": p.kind, "target": p.target, "body": p.body, "status": p.status,
            "result": p.result, "createdAt": _iso(p.created_at), "decidedAt": _iso(p.decided_at)}


# ---------- me, skills ----------

@app.get("/api/me")
def me(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    cred = db.get(JiraCredential, user.id)
    kc = db.get(KaptureCredential, user.id)
    return {**_user_out(user, request.app.state.skills),
            "jira": {"connected": bool(cred), "displayName": cred.display_name if cred else "",
                     "email": cred.email if cred else ""},
            "kapture": {"connected": bool(kc), "username": kc.username if kc else "",
                        "displayName": kc.display_name if kc else ""}}


@app.get("/api/skills")
def skills(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    all_skills = request.app.state.skills
    mine = set(allowed_skill_ids(user, list(all_skills)))
    pending = {r.skill_id for r in db.scalars(select(AccessRequest).where(AccessRequest.user_id == user.id,
                                                                          AccessRequest.status == "pending"))}
    models = {r.tool_id: r.model for r in db.scalars(select(ToolSetting))}
    return [{**sk.public(), "model": models.get(sk.id, sk.model), "granted": sk.id in mine, "requested": sk.id in pending}
            for sk in all_skills.values()]


@app.post("/api/skills/{skill_id}/request")
def request_access(skill_id: str, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if skill_id not in request.app.state.skills:
        raise HTTPException(404, "Unknown tool")
    if skill_id in allowed_skill_ids(user, list(request.app.state.skills)):
        return {"ok": True, "granted": True}
    exists = db.scalar(select(AccessRequest).where(AccessRequest.user_id == user.id, AccessRequest.skill_id == skill_id,
                                                   AccessRequest.status == "pending"))
    if not exists:
        db.add(AccessRequest(user_id=user.id, skill_id=skill_id))
        audit(db, "access_requested", user_id=user.id, skill_id=skill_id, outcome="pending")
        db.commit()
    return {"ok": True}


# ---------- conversations ----------

class NewConversation(BaseModel):
    skillId: str
    text: str = Field(min_length=1, max_length=20000)


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


@app.get("/api/conversations")
def list_conversations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Conversation).where(Conversation.user_id == user.id, Conversation.archived == False)  # noqa: E712
                      .order_by(Conversation.updated_at.desc()).limit(100))
    return [{"id": c.id, "skillId": c.skill_id, "title": c.title, "updatedAt": _iso(c.updated_at)} for c in rows]


def _start_turn(request: Request, db: Session, user: User, conv: Conversation, text: str) -> Run:
    worker: Worker = request.app.state.worker
    if worker.is_busy(conv.id):
        raise HTTPException(409, "A reply is still being written in this chat")
    run = Run(conversation_id=conv.id, user_id=user.id, skill_id=conv.skill_id)
    db.add(run)
    db.flush()
    db.add(Message(conversation_id=conv.id, role="user", content=text, run_id=run.id))
    db.add(RunEvent(run_id=run.id, conversation_id=conv.id, kind="status", payload={"status": "queued"}))
    conv.updated_at = now()
    audit(db, "run_started", user_id=user.id, skill_id=conv.skill_id, target=conv.title, outcome="queued", run=run.id)
    db.commit()
    if not worker.submit(run.id, conv.id):
        raise HTTPException(409, "A reply is still being written in this chat")
    return run


@app.post("/api/conversations")
def create_conversation(body: NewConversation, request: Request, user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    require_skill(request, user, body.skillId)
    if not request.app.state.skills[body.skillId].available:
        raise HTTPException(503, "One of this tool's skill files is missing on the server")
    conv = Conversation(user_id=user.id, skill_id=body.skillId, title=title_from(body.text))
    db.add(conv)
    db.flush()
    run = _start_turn(request, db, user, conv, body.text)
    return {"id": conv.id, "runId": run.id}


@app.post("/api/conversations/{cid}/messages")
def send_message(cid: str, body: NewMessage, request: Request, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    conv = _own_conversation(db, user, cid)
    require_skill(request, user, conv.skill_id)
    run = _start_turn(request, db, user, conv, body.text)
    return {"id": conv.id, "runId": run.id}


@app.get("/api/conversations/{cid}")
def get_conversation(cid: str, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _own_conversation(db, user, cid)
    messages = db.scalars(select(Message).where(Message.conversation_id == cid).order_by(Message.id)).all()
    runs = db.scalars(select(Run).where(Run.conversation_id == cid).order_by(Run.created_at)).all()
    events = db.scalars(select(RunEvent).where(RunEvent.conversation_id == cid,
                                               RunEvent.kind.in_(["step", "blocked", "file", "notice", "error"]))
                        .order_by(RunEvent.id)).all()
    proposals = db.scalars(select(Proposal).where(Proposal.conversation_id == cid).order_by(Proposal.created_at)).all()
    by_run: dict[str, list] = {}
    for e in events:
        by_run.setdefault(e.run_id, []).append({"id": e.id, "kind": e.kind, **e.payload})
    last_event = db.scalar(select(func.max(RunEvent.id)).where(RunEvent.conversation_id == cid)) or 0
    return {
        "id": conv.id, "skillId": conv.skill_id, "title": conv.title, "busy": request.app.state.worker.is_busy(cid),
        "lastEventId": last_event,
        "messages": [{"id": m.id, "role": m.role, "content": m.content, "runId": m.run_id, "at": _iso(m.created_at)}
                     for m in messages],
        "runs": [{"id": r.id, "status": r.status, "error": r.error, "durationMs": r.duration_ms, "costUsd": r.cost_usd,
                  "toolCalls": r.tool_calls, "guardBlocks": r.guard_blocks, "codeShas": r.code_shas,
                  "events": by_run.get(r.id, []), "startedAt": _iso(r.started_at)} for r in runs],
        "proposals": [_proposal_out(p) for p in proposals],
    }


@app.get("/api/conversations/{cid}/events")
async def stream_events(cid: str, request: Request, after: int = 0, user: User = Depends(current_user)):
    db0 = SessionLocal()
    try:
        _own_conversation(db0, user, cid)
    finally:
        db0.close()
    worker: Worker = request.app.state.worker

    def fetch(last: int):
        db = SessionLocal()
        try:
            rows = db.scalars(select(RunEvent).where(RunEvent.conversation_id == cid, RunEvent.id > last)
                              .order_by(RunEvent.id).limit(200)).all()
            return [(e.id, e.kind, e.payload, e.run_id) for e in rows]
        finally:
            db.close()

    async def gen():
        last, idle = after, 0.0
        yield "retry: 2000\n\n"
        while not await request.is_disconnected():
            rows = await run_in_threadpool(fetch, last)
            for eid, kind, payload, run_id in rows:
                last = eid
                yield f"id: {eid}\nevent: {kind}\ndata: {json.dumps({**payload, 'runId': run_id})}\n\n"
            if rows:
                idle = 0.0
            else:
                idle += 0.6
                if idle >= 15:
                    yield ": keep-alive\n\n"
                    idle = 0.0
                if not worker.is_busy(cid) and after >= 0:
                    # Nothing running and nothing new: tell the client it can close.
                    yield "event: idle\ndata: {}\n\n"
                    return
            await asyncio.sleep(0.6)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/conversations/{cid}/files")
def list_files(cid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _own_conversation(db, user, cid)
    out = S.data_dir / "conversations" / cid / "out"
    if not out.exists():
        return []
    return sorted([{"name": p.name, "size": p.stat().st_size, "modified": p.stat().st_mtime} for p in out.iterdir()
                   if p.is_file()], key=lambda x: -x["modified"])


@app.get("/api/conversations/{cid}/files/{name}")
def get_file(cid: str, name: str, download: bool = False, user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    _own_conversation(db, user, cid)
    if not re.fullmatch(r"[A-Za-z0-9._ ()+-]+", name) or ".." in name:
        raise HTTPException(400, "Bad file name")
    path = S.data_dir / "conversations" / cid / "out" / name
    if not path.is_file():
        raise HTTPException(404, "File not found")
    media, disposition, headers = file_response_headers(path, download)
    return FileResponse(path, media_type=media, filename=name, content_disposition_type=disposition, headers=headers)


@app.delete("/api/conversations/{cid}")
def archive_conversation(cid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _own_conversation(db, user, cid)
    conv.archived = True
    db.commit()
    return {"ok": True}


# ---------- proposals (the only writes) ----------

class Approve(BaseModel):
    body: str | None = Field(default=None, max_length=30000)


@app.post("/api/proposals/{pid}/approve")
def approve(pid: str, body: Approve, request: Request, user: User = Depends(current_user),
            db: Session = Depends(get_db)):
    p = db.get(Proposal, pid)
    if p is None or p.user_id != user.id:
        raise HTTPException(404, "Draft not found")
    if p.status != "pending":
        raise HTTPException(409, f"This draft is already {p.status}")
    conv = db.get(Conversation, p.conversation_id)
    require_skill(request, user, conv.skill_id)
    cred = db.get(JiraCredential, user.id)
    if cred is None:
        raise HTTPException(412, "Connect your Jira account first (Connections page)")
    if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}-\d{1,7}", p.target):
        raise HTTPException(400, "Draft has an invalid issue key")
    text = body.body if body.body is not None else p.body
    edited = body.body is not None and body.body != p.body
    try:
        result = jira_api.post_comment(S.jira_site, cred.email, request.app.state.vault.open(cred.token_enc), p.target,
                                       jira_api.md_to_wiki(text), base=cred.api_base or "")
    except Exception as exc:  # noqa: BLE001
        p.result = {"error": str(exc)[:500]}
        audit(db, "proposal_post_failed", user_id=user.id, skill_id=conv.skill_id, target=p.target, outcome="failed",
              proposal=p.id, error=str(exc)[:300])
        db.commit()
        raise HTTPException(502, f"Jira did not accept the comment: {str(exc)[:200]}") from exc
    p.body, p.status, p.result, p.decided_at = text, "posted", result, now()
    db.add(RunEvent(run_id=p.run_id, conversation_id=p.conversation_id, kind="proposal_update",
                    payload={"id": p.id, "status": "posted", "result": result}))
    audit(db, "proposal_posted", user_id=user.id, skill_id=conv.skill_id, target=p.target, outcome="posted",
          proposal=p.id, edited=edited, comment_id=result.get("commentId"), as_user=cred.display_name)
    db.commit()
    return _proposal_out(p)


@app.post("/api/proposals/{pid}/discard")
def discard(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(Proposal, pid)
    if p is None or p.user_id != user.id:
        raise HTTPException(404, "Draft not found")
    if p.status != "pending":
        raise HTTPException(409, f"This draft is already {p.status}")
    p.status, p.decided_at = "discarded", now()
    conv = db.get(Conversation, p.conversation_id)
    audit(db, "proposal_discarded", user_id=user.id, skill_id=conv.skill_id, target=p.target, outcome="discarded",
          proposal=p.id)
    db.commit()
    return _proposal_out(p)


# ---------- connections ----------

class JiraConnect(BaseModel):
    email: str
    token: str = Field(min_length=10, max_length=500)


@app.put("/api/me/jira")
def connect_jira(body: JiraConnect, request: Request, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    try:
        me_ = jira_api.verify(S.jira_site, body.email.strip(), body.token.strip(), S.jira_cloud_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    cred = db.get(JiraCredential, user.id) or JiraCredential(user_id=user.id)
    cred.email, cred.token_enc = body.email.strip(), request.app.state.vault.seal(body.token.strip())
    cred.account_id, cred.display_name, cred.verified_at = me_["accountId"], me_["displayName"], now()
    cred.api_base = me_.get("base", "")
    db.merge(cred)
    audit(db, "jira_connected", user_id=user.id, target=me_["displayName"], outcome="ok")
    db.commit()
    return {"connected": True, "displayName": me_["displayName"], "email": cred.email}


@app.delete("/api/me/jira")
def disconnect_jira(user: User = Depends(current_user), db: Session = Depends(get_db)):
    cred = db.get(JiraCredential, user.id)
    if cred:
        db.delete(cred)
        audit(db, "jira_disconnected", user_id=user.id, outcome="ok")
        db.commit()
    return {"connected": False}


class KaptureConnect(BaseModel):
    username: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=500)


@app.put("/api/me/kapture")
def connect_kapture(body: KaptureConnect, request: Request, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    try:
        me_ = kapture_api.verify(body.username.strip(), body.password)
    except ValueError as exc:
        audit(db, "kapture_connect_failed", user_id=user.id, target=body.username.strip()[:200], outcome="rejected")
        db.commit()
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - server not registered, npx missing, network
        raise HTTPException(503, f"Could not reach Kapture: {str(exc)[:200]}") from exc
    kc = db.get(KaptureCredential, user.id) or KaptureCredential(user_id=user.id)
    kc.username, kc.password_enc = body.username.strip(), request.app.state.vault.seal(body.password)
    kc.display_name, kc.verified_at = me_["name"], now()
    db.merge(kc)
    audit(db, "kapture_connected", user_id=user.id, target=me_["name"], outcome="ok")
    db.commit()
    return {"connected": True, "username": kc.username, "displayName": kc.display_name}


@app.delete("/api/me/kapture")
def disconnect_kapture(user: User = Depends(current_user), db: Session = Depends(get_db)):
    kc = db.get(KaptureCredential, user.id)
    if kc:
        db.delete(kc)
        audit(db, "kapture_disconnected", user_id=user.id, outcome="ok")
        db.commit()
    return {"connected": False}


@app.get("/api/connections")
def connections(request: Request, user: User = Depends(current_user)):
    claude_json = Path.home() / ".claude.json"
    registered = set(json.loads(claude_json.read_text()).get("mcpServers", {})) if claude_json.exists() else set()
    skills = request.app.state.skills
    used_by: dict[str, list[str]] = {}
    for sk in skills.values():
        for srv in sk.mcp_servers:
            used_by.setdefault(srv, []).append(sk.name)
        if sk.atlassian_read:
            used_by.setdefault("atlassian", []).append(sk.name)
        for r in sk.repos:
            used_by.setdefault("repo:" + r, []).append(sk.name)
    labels = {"mysql-agent": ("MySQL replicas", "mysql-agent via SSH bastion; SELECT only, catalog servers only"),
              "unitrail": ("Unitrail logs", "Grafana Loki; tenant required")}
    shared = [{"id": "atlassian", "name": "Jira and Confluence (read)", "detail": "Atlassian connector of the platform owner"
               " (pilot); a read-only service account in production", "ok": True, "usedBy": used_by.get("atlassian", [])}]
    for srv, (name, detail) in labels.items():
        if srv in used_by:
            shared.append({"id": srv, "name": name, "detail": detail, "ok": srv in registered, "usedBy": used_by[srv]})
    repos = [{**repo_status(r), "usedBy": used_by.get("repo:" + r.name, [])} for r in request.app.state.repos.values()]
    return {"shared": shared, "repos": repos}


# ---------- admin ----------

class AdminUserIn(BaseModel):
    email: str
    name: str = ""
    roleId: int | None = None
    isAdmin: bool = False


class AdminUserPatch(BaseModel):
    roleId: int | None = None
    clearRole: bool = False
    isAdmin: bool | None = None
    disabled: bool | None = None
    extraSkills: list[str] | None = None


class RoleIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    skills: list[str] = []


@app.get("/api/admin/users")
def admin_users(request: Request, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [_user_out(u, request.app.state.skills) for u in db.scalars(select(User).order_by(User.name))]


@app.post("/api/admin/users")
def admin_add_user(body: AdminUserIn, request: Request, admin: User = Depends(require_admin),
                   db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    if not email.endswith("@" + S.allowed_domain):
        raise HTTPException(400, f"Only @{S.allowed_domain} accounts")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "User already exists")
    u = User(email=email, name=body.name or email.split("@")[0], role_id=body.roleId, is_admin=body.isAdmin)
    db.add(u)
    db.flush()
    audit(db, "user_added", user_id=admin.id, target=email, outcome="ok", role=body.roleId, admin=body.isAdmin)
    db.commit()
    db.refresh(u)
    return _user_out(u, request.app.state.skills)


@app.patch("/api/admin/users/{uid}")
def admin_patch_user(uid: int, body: AdminUserPatch, request: Request, admin: User = Depends(require_admin),
                     db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if u is None:
        raise HTTPException(404, "User not found")
    changes = {}
    if body.clearRole:
        u.role_id, changes["role"] = None, None
    elif body.roleId is not None:
        if db.get(Role, body.roleId) is None:
            raise HTTPException(400, "Unknown role")
        u.role_id, changes["role"] = body.roleId, body.roleId
    if body.isAdmin is not None:
        if u.id == admin.id and not body.isAdmin:
            raise HTTPException(400, "You cannot remove your own admin rights")
        u.is_admin, changes["admin"] = body.isAdmin, body.isAdmin
    if body.disabled is not None:
        if u.id == admin.id:
            raise HTTPException(400, "You cannot disable yourself")
        u.disabled, changes["disabled"] = body.disabled, body.disabled
    if body.extraSkills is not None:
        valid = [sid for sid in body.extraSkills if sid in request.app.state.skills]
        u.extra_skills = [UserSkill(user_id=u.id, skill_id=sid) for sid in sorted(set(valid))]
        changes["extraSkills"] = valid
    audit(db, "user_changed", user_id=admin.id, target=u.email, outcome="ok", **changes)
    db.commit()
    db.refresh(u)
    return _user_out(u, request.app.state.skills)


@app.get("/api/admin/roles")
def admin_roles(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    counts = dict(db.execute(select(User.role_id, func.count()).group_by(User.role_id)).all())
    return [{"id": r.id, "name": r.name, "description": r.description, "skills": [x.skill_id for x in r.skills],
             "userCount": counts.get(r.id, 0)} for r in db.scalars(select(Role).order_by(Role.name))]


@app.post("/api/admin/roles")
def admin_create_role(body: RoleIn, request: Request, admin: User = Depends(require_admin),
                      db: Session = Depends(get_db)):
    if db.scalar(select(Role).where(Role.name == body.name)):
        raise HTTPException(409, "A role with that name exists")
    r = Role(name=body.name, description=body.description)
    r.skills = [RoleSkill(skill_id=s) for s in sorted(set(body.skills)) if s in request.app.state.skills]
    db.add(r)
    audit(db, "role_created", user_id=admin.id, target=body.name, outcome="ok", skills=body.skills)
    db.commit()
    return {"id": r.id}


@app.put("/api/admin/roles/{rid}")
def admin_update_role(rid: int, body: RoleIn, request: Request, admin: User = Depends(require_admin),
                      db: Session = Depends(get_db)):
    r = db.get(Role, rid)
    if r is None:
        raise HTTPException(404, "Role not found")
    r.name, r.description = body.name, body.description
    r.skills = [RoleSkill(role_id=r.id, skill_id=s) for s in sorted(set(body.skills)) if s in request.app.state.skills]
    audit(db, "role_changed", user_id=admin.id, target=body.name, outcome="ok", skills=body.skills)
    db.commit()
    return {"ok": True}


@app.delete("/api/admin/roles/{rid}")
def admin_delete_role(rid: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    r = db.get(Role, rid)
    if r is None:
        raise HTTPException(404, "Role not found")
    audit(db, "role_deleted", user_id=admin.id, target=r.name, outcome="ok")
    db.delete(r)
    db.commit()
    return {"ok": True}


@app.get("/api/admin/requests")
def admin_requests(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(AccessRequest).where(AccessRequest.status == "pending").order_by(AccessRequest.created_at))
    return [{"id": r.id, "skillId": r.skill_id, "createdAt": _iso(r.created_at),
             "user": {"id": r.user.id, "name": r.user.name, "email": r.user.email,
                      "role": r.user.role.name if r.user.role else None, "roleId": r.user.role_id}} for r in rows]


class Decision(BaseModel):
    decision: str = Field(pattern="^(grant_user|grant_role|decline)$")


@app.post("/api/admin/requests/{rid}")
def admin_decide(rid: int, body: Decision, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    r = db.get(AccessRequest, rid)
    if r is None or r.status != "pending":
        raise HTTPException(404, "Request not found")
    u = r.user
    if body.decision == "grant_user":
        if r.skill_id not in {x.skill_id for x in u.extra_skills}:
            u.extra_skills.append(UserSkill(user_id=u.id, skill_id=r.skill_id))
        r.status = "granted"
    elif body.decision == "grant_role":
        if u.role is None:
            raise HTTPException(400, "The user has no role; grant to the user instead")
        if r.skill_id not in {x.skill_id for x in u.role.skills}:
            u.role.skills.append(RoleSkill(role_id=u.role.id, skill_id=r.skill_id))
        r.status = "granted"
    else:
        r.status = "declined"
    r.decided_by = admin.id
    audit(db, "access_decided", user_id=admin.id, skill_id=r.skill_id, target=u.email, outcome=r.status,
          decision=body.decision)
    db.commit()
    return {"ok": True, "status": r.status}


@app.get("/api/admin/usage")
def admin_usage(request: Request, days: int = 30, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    since = now() - timedelta(days=max(1, min(days, 365)))
    runs = db.scalars(select(Run).where(Run.created_at >= since)).all()
    users = {u.id: u for u in db.scalars(select(User))}
    skills = request.app.state.skills
    approvals = db.scalars(select(Proposal).where(Proposal.created_at >= since)).all()

    def blank():
        return {"runs": 0, "failed": 0, "costUsd": 0.0, "inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0,
                "durationMs": 0, "toolCalls": 0, "guardBlocks": 0}

    def add(acc, r: Run):
        acc["runs"] += 1
        acc["failed"] += r.status == "failed"
        acc["costUsd"] += r.cost_usd
        acc["inputTokens"] += r.input_tokens + r.cache_write_tokens
        acc["outputTokens"] += r.output_tokens
        acc["cacheReadTokens"] += r.cache_read_tokens
        acc["durationMs"] += r.duration_ms
        acc["toolCalls"] += r.tool_calls
        acc["guardBlocks"] += r.guard_blocks

    total, by_user, by_skill, by_day = blank(), {}, {}, {}
    for r in runs:
        add(total, r)
        bu = by_user.setdefault(r.user_id, {**blank(), "skills": {}, "lastRunAt": None})
        add(bu, r)
        add(bu["skills"].setdefault(r.skill_id, blank()), r)
        if bu["lastRunAt"] is None or r.created_at > bu["lastRunAt"]:
            bu["lastRunAt"] = r.created_at
        add(by_skill.setdefault(r.skill_id, blank()), r)
        day = r.created_at.date().isoformat()
        add(by_day.setdefault(day, blank()), r)
    posted = {}
    for p in approvals:
        d = posted.setdefault(p.user_id, {"drafted": 0, "posted": 0, "discarded": 0})
        d["drafted"] += 1
        d["posted"] += p.status == "posted"
        d["discarded"] += p.status == "discarded"
    return {
        "days": days, "total": total,
        "byUser": sorted([{"user": {"id": uid, "name": users[uid].name, "email": users[uid].email,
                                    "role": users[uid].role.name if users[uid].role else None},
                           **{k: v for k, v in acc.items() if k != "lastRunAt"}, "lastRunAt": _iso(acc["lastRunAt"]),
                           "skills": [{"skillId": sid, "name": skills[sid].name if sid in skills else sid, **sacc}
                                      for sid, sacc in acc["skills"].items()],
                           "writes": posted.get(uid, {"drafted": 0, "posted": 0, "discarded": 0})}
                          for uid, acc in by_user.items() if uid in users], key=lambda x: -x["costUsd"]),
        "bySkill": [{"skillId": sid, "name": skills[sid].name if sid in skills else sid, **acc}
                    for sid, acc in sorted(by_skill.items(), key=lambda kv: -kv[1]["costUsd"])],
        "byDay": [{"day": d, **acc} for d, acc in sorted(by_day.items())],
    }


@app.get("/api/admin/audit")
def admin_audit(limit: int = 200, action: str = "", _: User = Depends(require_admin), db: Session = Depends(get_db)):
    q = select(Audit).order_by(Audit.id.desc()).limit(max(1, min(limit, 1000)))
    if action:
        q = q.where(Audit.action == action)
    users = {u.id: u for u in db.scalars(select(User))}
    return [{"id": a.id, "at": _iso(a.at), "action": a.action, "skillId": a.skill_id, "target": a.target,
             "outcome": a.outcome, "detail": a.detail,
             "user": {"id": a.user_id, "name": users[a.user_id].name} if a.user_id in users else None}
            for a in db.scalars(q)]


# ---------- knowledge base: internal API for skill runs (per-run token, localhost only) ----------

class KbSearchIn(BaseModel):
    query: str = Field(max_length=500)
    limit: int = 5


class KbGetIn(BaseModel):
    title: str = Field(max_length=200)


class KbProposeIn(BaseModel):
    note_type: str
    note_title: str = Field(max_length=200)
    fact: str = Field(default="", max_length=2000)
    source: str = Field(default="", max_length=300)
    anchor: str = Field(default="", max_length=200)
    links: list[str] = []
    tenant: str = ""
    server: str = ""


def _run_ctx(request: Request) -> kb.RunCtx:
    """Internal calls are authorised by the per-run token alone. It is random, lives only while its run is live,
    and is never sent to a browser, so the caller's network address adds nothing (and is meaningless behind a
    load balancer)."""
    ctx = RUN_TOKENS.get(request.headers.get("X-Run-Token", ""))
    if ctx is None:
        raise HTTPException(403, "Not a live skill run")
    return ctx


@app.post("/internal/kb/search", include_in_schema=False)
def internal_kb_search(body: KbSearchIn, request: Request, db: Session = Depends(get_db)):
    ctx = _run_ctx(request)
    notes = kb.search(db, body.query, max(1, min(body.limit, 8)))
    audit(db, "kb_lookup", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.query[:200], outcome=str(len(notes)),
          run=ctx.run_id)
    db.commit()
    if not notes:
        return {"text": "No notes match. Explore as usual, and save what you verify with kb_propose."}
    return {"text": "\n\n".join(kb.render(db, n, max_facts=6, body_chars=400) for n in notes)}


@app.post("/internal/kb/get", include_in_schema=False)
def internal_kb_get(body: KbGetIn, request: Request, db: Session = Depends(get_db)):
    ctx = _run_ctx(request)
    note = kb.get_note(db, body.title)
    audit(db, "kb_lookup", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.title[:200],
          outcome="1" if note else "0", run=ctx.run_id)
    db.commit()
    chars = 14000 if note is not None and note.type == "doc" else 3000
    return {"text": kb.render(db, note, max_facts=20, body_chars=chars) if note else f"No note titled {body.title!r}."}


@app.post("/internal/kb/propose", include_in_schema=False)
def internal_kb_propose(body: KbProposeIn, request: Request, db: Session = Depends(get_db)):
    ctx = _run_ctx(request)
    try:
        res = kb.propose(db, ctx, **body.model_dump())
    except kb.KbReject as exc:
        db.rollback()
        audit(db, "kb_rejected", user_id=ctx.user_id, skill_id=ctx.skill_id, target=body.note_title[:200],
              outcome="rejected", reason=str(exc)[:300], source=body.source[:200], run=ctx.run_id)
        db.commit()
        raise HTTPException(422, str(exc)) from exc
    audit(db, "kb_saved", user_id=ctx.user_id, skill_id=ctx.skill_id, target=res["note"], outcome=res["status"],
          source=body.source[:200], run=ctx.run_id)
    db.commit()
    return {"text": res["message"], **res}


# ---------- tools: model per tool (admin) ----------

class ToolModelIn(BaseModel):
    model: str


def _tool_admin_out(t, models: dict) -> dict:
    return {**t.public(), "model": models.get(t.id, t.model), "manifestModel": t.model,
            "overridden": t.id in models}


@app.get("/api/admin/tools")
def admin_tools(request: Request, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    models = {r.tool_id: r.model for r in db.scalars(select(ToolSetting))}
    return {"tools": [_tool_admin_out(t, models) for t in request.app.state.skills.values()],
            "modelOptions": MODEL_OPTIONS}


@app.put("/api/admin/tools/{tool_id}/model")
def admin_set_tool_model(tool_id: str, body: ToolModelIn, request: Request, admin: User = Depends(require_admin),
                         db: Session = Depends(get_db)):
    tool = request.app.state.skills.get(tool_id)
    if tool is None:
        raise HTTPException(404, "Unknown tool")
    if body.model not in MODEL_IDS:
        raise HTTPException(400, f"Model must be one of {sorted(MODEL_IDS)}")
    row = db.get(ToolSetting, tool_id)
    old = row.model if row else tool.model
    if old == body.model:
        return {"ok": True, "model": old, "changed": False}
    if row is None:
        row = ToolSetting(tool_id=tool_id, model=body.model)
        db.add(row)
    row.model, row.updated_by, row.updated_at = body.model, admin.id, now()
    db.add(ToolSettingChange(tool_id=tool_id, field="model", old_value=old, new_value=body.model, user_id=admin.id))
    audit(db, "tool_model_changed", user_id=admin.id, skill_id=tool_id, target=tool.name, outcome="ok",
          old=old, new=body.model)
    db.commit()
    return {"ok": True, "model": body.model, "changed": True}


@app.get("/api/admin/tools/history")
def admin_tool_history(request: Request, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    users = {u.id: u for u in db.scalars(select(User))}
    tools = request.app.state.skills
    rows = db.scalars(select(ToolSettingChange).order_by(ToolSettingChange.id.desc()).limit(200))
    return [{"id": r.id, "at": _iso(r.at), "toolId": r.tool_id, "tool": tools[r.tool_id].name if r.tool_id in tools else r.tool_id,
             "field": r.field, "from": r.old_value, "to": r.new_value,
             "user": {"id": r.user_id, "name": users[r.user_id].name, "email": users[r.user_id].email} if r.user_id in users else None}
            for r in rows]


# ---------- knowledge base: help-site import (admin) ----------

@app.post("/api/admin/kb/import-sites")
def admin_kb_import_sites(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    from platform_api import docsites
    if docsites.PROGRESS.state == "running":
        return docsites.PROGRESS.as_dict()
    audit(db, "kb_sites_import", user_id=admin.id, outcome="started")
    db.commit()
    import threading
    threading.Thread(target=docsites.run_import, args=(SessionLocal,), name="docsites-import", daemon=True).start()
    import time as _t
    _t.sleep(0.2)
    return docsites.PROGRESS.as_dict()


@app.get("/api/admin/kb/import-sites")
def admin_kb_import_sites_status(_: User = Depends(require_admin)):
    from platform_api import docsites
    return docsites.PROGRESS.as_dict()


# ---------- knowledge base: admin ----------

class KbNotePatch(BaseModel):
    summary: str | None = None
    archived: bool | None = None


class KbFactPatch(BaseModel):
    status: str = Field(pattern="^(active|archived)$")


@app.get("/api/admin/kb/graph")
def admin_kb_graph(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    g = kb.graph(db)
    week = now() - timedelta(days=7)
    acts = dict(db.execute(select(Audit.action, func.count()).where(Audit.at >= week,
                Audit.action.in_(["kb_lookup", "kb_saved", "kb_rejected"])).group_by(Audit.action)).all())
    g["stats"] = {"notes": len(g["nodes"]), "links": len(g["edges"]), "facts": sum(n["facts"] for n in g["nodes"]),
                  "stale": sum(n["stale"] for n in g["nodes"]), "lookups7d": acts.get("kb_lookup", 0),
                  "saved7d": acts.get("kb_saved", 0), "rejected7d": acts.get("kb_rejected", 0)}
    return g


@app.get("/api/admin/kb/notes/{nid}")
def admin_kb_note(nid: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    from platform_api.db import KbNote
    note = db.get(KbNote, nid)
    if note is None:
        raise HTTPException(404, "Note not found")
    return kb.note_detail(db, note)


@app.get("/api/admin/kb/search")
def admin_kb_search(q: str = "", limit: int = 20, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    return kb.admin_search(db, q[:200], max(1, min(limit, 50)))


@app.get("/api/admin/kb/notes/{nid}/export")
def admin_kb_note_export(nid: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    from urllib.parse import quote

    from platform_api.db import KbNote
    note = db.get(KbNote, nid)
    if note is None:
        raise HTTPException(404, "Note not found")
    name = kb._md_name(note)
    audit(db, "kb_note_export", user_id=admin.id, target=note.slug, outcome="ok")
    db.commit()
    return Response(kb.note_markdown(db, note), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"note.md\"; filename*=UTF-8''{quote(name)}"})


@app.patch("/api/admin/kb/notes/{nid}")
def admin_kb_note_patch(nid: int, body: KbNotePatch, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    from platform_api.db import KbNote
    note = db.get(KbNote, nid)
    if note is None:
        raise HTTPException(404, "Note not found")
    if body.summary is not None:
        note.summary = body.summary.strip()
    if body.archived is not None:
        note.archived = body.archived
    note.updated_at = now()
    kb.index_note(db, note)
    audit(db, "kb_note_changed", user_id=admin.id, target=note.slug, outcome="ok",
          archived=body.archived, summary_changed=body.summary is not None)
    db.commit()
    return kb.note_detail(db, note)


@app.patch("/api/admin/kb/facts/{fid}")
def admin_kb_fact_patch(fid: int, body: KbFactPatch, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    from platform_api.db import KbFact, KbNote
    f = db.get(KbFact, fid)
    if f is None:
        raise HTTPException(404, "Fact not found")
    f.status = body.status
    note = db.get(KbNote, f.note_id)
    kb.index_note(db, note)
    audit(db, "kb_fact_changed", user_id=admin.id, target=note.slug, outcome=body.status, fact=fid)
    db.commit()
    return kb.note_detail(db, note)


@app.post("/api/admin/kb/recheck")
def admin_kb_recheck(request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    for name in request.app.state.repos:
        from platform_api.repos import refresh
        try:
            refresh(request.app.state.repos[name])
        except Exception:  # noqa: BLE001 - recheck against whatever copy we have
            logging.getLogger("platform.kb").warning("repo refresh failed for %s; rechecking the existing copy", name,
                                                     exc_info=True)
    counts = kb.recheck_code_facts(db, request.app.state.repos)
    audit(db, "kb_recheck", user_id=admin.id, outcome="ok", **counts)
    db.commit()
    return counts


@app.post("/api/admin/kb/import-seed")
def admin_kb_import(request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    skills = request.app.state.skills
    sonic = skills["sonic"].entry if "sonic" in skills else None
    oncall = skills["oncall"].skill_dir if "oncall" in skills else None
    counts = kb.import_seed(db, sonic, oncall)
    audit(db, "kb_seed_import", user_id=admin.id, outcome="ok", **counts)
    db.commit()
    return counts


@app.get("/api/admin/kb/export")
def admin_kb_export(fmt: str = "obsidian", _: User = Depends(require_admin), db: Session = Depends(get_db)):
    stamp = now().strftime("%Y%m%d")
    if fmt == "obsidian":
        return Response(kb.export_vault(db), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="unitool-knowledge-{stamp}.zip"'})
    if fmt == "graphml":
        return Response(kb.export_graphml(db), media_type="application/xml",
                        headers={"Content-Disposition": f'attachment; filename="unitool-knowledge-{stamp}.graphml"'})
    if fmt == "json":
        return Response(kb.as_json(db), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="unitool-knowledge-{stamp}.json"'})
    raise HTTPException(400, "fmt must be obsidian, graphml or json")


# ---------- web app ----------

if S.web_dist.is_dir():
    app.mount("/assets", StaticFiles(directory=S.web_dist / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith(("api/", "auth/")):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    top = S.web_dist / path
    if path and "/" not in path and top.is_file():          # favicon and other root files from web/public
        return FileResponse(top)
    index = S.web_dist / "index.html"
    if not index.is_file():
        return JSONResponse({"detail": "Web app not built. Run: cd web && npm install && npm run build"}, status_code=503)
    return FileResponse(index)
