"""Run workers: claim queued turns from the database, run them, and record everything as it happens.

Two ways to run them:
- inside the API process (WORKERS_IN_API=1, the default locally): a few threads next to the web server;
- as their own process (python -m platform_api.worker_main), as many processes and hosts as needed, each with
  WORKER_SLOTS threads. The API then sets WORKERS_IN_API=0.

Either way the queue, run tokens and the "chat is busy" state live in the database, so nothing is lost or
duplicated when processes start, stop or crash.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from platform_api import knowledge
from platform_api.config import Settings
from platform_api.db import (
    Conversation,
    JiraCredential,
    KaptureCredential,
    Message,
    Proposal,
    Run,
    RunEvent,
    SessionLocal,
    User,
    audit,
    now,
)
from platform_api.observability import request_id_var
from platform_api.repos import Repo
from platform_api.runner import RunError, run_turn
from platform_api.security import Vault
from platform_api.services import claude_access, connector_admin, spend
from platform_api.services import runs as run_queue
from platform_api.services.tool_registry import ToolRegistry, draft_tool
from platform_api.tools import Tool

log = logging.getLogger("platform.worker")
IDLE_POLL_S = (0.25, 1.0)           # poll quickly after work, back off to once a second when idle


def session_totals(res: Any) -> dict[str, Any]:
    """Cumulative numbers Claude reports for the whole (possibly resumed) session."""
    mu = res.model_usage or {}
    if mu:
        tot = {"input": sum(int(m.get("inputTokens") or 0) for m in mu.values()),
               "output": sum(int(m.get("outputTokens") or 0) for m in mu.values()),
               "cacheRead": sum(int(m.get("cacheReadInputTokens") or 0) for m in mu.values()),
               "cacheWrite": sum(int(m.get("cacheCreationInputTokens") or 0) for m in mu.values())}
    else:
        u = res.usage or {}
        tot = {"input": int(u.get("input_tokens") or 0), "output": int(u.get("output_tokens") or 0),
               "cacheRead": int(u.get("cache_read_input_tokens") or 0),
               "cacheWrite": int(u.get("cache_creation_input_tokens") or 0)}
    return {"session": res.session_id, "cost": float(res.cost_usd or 0), **tot}


def turn_usage(prev: dict[str, Any], res: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """This turn's own usage = session totals now minus totals after the previous turn of the same session."""
    now_ = session_totals(res)
    same = bool(prev) and prev.get("session") == now_["session"]
    keys = ("cost", "input", "output", "cacheRead", "cacheWrite")
    delta = {k: max(0, now_[k] - (prev.get(k, 0) if same else 0)) for k in keys}
    delta["cost"] = round(delta["cost"], 6)
    return delta, now_


def with_approved_connectors(tool: Tool, allowed: dict[str, set[str]]) -> Tool:
    """Leave out connectors that are no longer approved, and tools a reviewer has since unticked. Connectors the
    database does not know (none, once the catalog is seeded) are left as they are."""
    from dataclasses import replace
    servers = tuple(n for n in tool.mcp_servers if n not in allowed or allowed[n])

    def ok(name: str) -> bool:
        for server, names in allowed.items():
            prefix = f"mcp__{server}__"
            if name.startswith(prefix):
                return server in servers and name[len(prefix):] in names
        return True
    return replace(tool, mcp_servers=servers, mcp_tools=tuple(t for t in tool.mcp_tools if ok(t)))


def with_chat_model(tool: Tool, chat_model: str) -> Tool:
    """The tool with the model this chat picked, if the tool allows it; otherwise its default."""
    from dataclasses import replace
    return replace(tool, model=chat_model) if chat_model and chat_model in tool.allowed_models else tool


class RunExecutor:
    """Runs one claimed turn end to end."""

    def __init__(self, s: Settings, registry: ToolRegistry, repos: dict[str, Repo], vault: Vault,
                 worker_id: str) -> None:
        self.s, self.registry, self.repos, self.vault, self.worker_id = s, registry, repos, vault, worker_id

    def execute(self, claimed: run_queue.Claimed) -> None:
        token = request_id_var.set(f"run-{claimed.run_id[:12]}")
        stop_beat = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(claimed.run_id, stop_beat), daemon=True,
                                name=f"heartbeat-{claimed.run_id[:8]}")
        beat.start()
        try:
            with SessionLocal() as db:
                self._execute(db, claimed)
        finally:
            stop_beat.set()
            request_id_var.reset(token)

    def _heartbeat(self, run_id: str, stop: threading.Event) -> None:
        while not stop.wait(run_queue.HEARTBEAT_EVERY_S):
            try:
                with SessionLocal() as db:
                    run_queue.heartbeat(db, run_id, self.worker_id)
            except Exception:  # noqa: BLE001 - a missed beat is tolerated; the reaper waits several
                log.warning("heartbeat failed for run %s", run_id, exc_info=True)

    def _execute(self, db: Session, claimed: run_queue.Claimed) -> None:
        run = db.get(Run, claimed.run_id)
        if run is None:
            return
        conv = db.get(Conversation, run.conversation_id)
        user = db.get(User, run.user_id)
        if conv is not None and conv.mode == "test":       # a private test of the tool's draft
            base_tool = draft_tool(db, self.s, run.skill_id)
        else:
            base_tool = self.registry.get(db).get(run.skill_id)
        prompt_msg = db.query(Message).filter_by(run_id=run.id, role="user").one_or_none()
        if conv is None or user is None or base_tool is None or prompt_msg is None:
            self._finish(db, run, "failed", "this turn's chat, user, tool or message no longer exists")
            return
        tool = with_chat_model(base_tool, conv.model)
        extra_servers, allowed = connector_admin.run_servers(db, self.vault, tool.mcp_servers)
        tool = with_approved_connectors(tool, allowed)
        run.tool_version_id, run.claude_mode = tool.version_id, tool.claude_mode
        emit = self._emitter(db, run, conv, user, tool)
        emit("status", {"status": "running"})
        workdir = self.s.data_dir / "conversations" / conv.id
        kcred = db.get(KaptureCredential, user.id) if "kapture" in tool.mcp_servers else None
        kapture_login = (kcred.username, self.vault.open(kcred.password_enc)) if kcred else None
        # Runs read Jira and Confluence with the person's own Jira token, through Unitool's read-only server (runs
        # use explicit Claude credentials, which never carry a claude.ai connector). Decrypted only when needed.
        jcred = db.get(JiraCredential, user.id) if tool.atlassian_read else None
        jira_login = (jcred.email, self.vault.open(jcred.token_enc), jcred.api_base or "") if jcred else None
        try:
            credential = claude_access.credential_for(db, self.vault, tool, user)
            try:
                budget_usd = spend.reserve(db, tool, user, run, self.s.run_budget_max_usd)
            except ValueError as exc:
                raise RunError(str(exc)) from exc
            known = knowledge.prefetch(db, f"{conv.title}\n{prompt_msg.content}")
            res, shas, files = run_turn(s=self.s, skill=tool, repos=self.repos, workdir=workdir,
                                        prompt=prompt_msg.content, user_name=user.name, user_email=user.email,
                                        resume=conv.claude_session_id, emit=emit, known=known,
                                        run_token=claimed.token, credential=credential, budget_usd=budget_usd,
                                        kapture_login=kapture_login,
                                        jira_login=jira_login, run_id=run.id, extra_servers=extra_servers)
            delta, totals = turn_usage(conv.session_totals or {}, res)
            run.duration_ms = res.duration_ms
            run.cost_usd, run.input_tokens, run.output_tokens = delta["cost"], delta["input"], delta["output"]
            run.cache_read_tokens, run.cache_write_tokens = delta["cacheRead"], delta["cacheWrite"]
            conv.session_totals = totals
            run.tool_calls, run.guard_blocks, run.code_shas = res.tool_calls, res.guard_blocks, shas
            if res.session_id:
                conv.claude_session_id = res.session_id
            for f in files:
                emit("file", f)
            if res.is_error:
                error = res.error or "the run failed"
                if claude_access.looks_like_auth_failure(error):
                    error = claude_access.note_auth_failure(db, tool, user, error)
                raise RunError(error)
            db.add(Message(conversation_id=conv.id, role="assistant", content=res.final_text, run_id=run.id))
            audit(db, "run_finished", user_id=user.id, skill_id=tool.id, target=conv.title, outcome="done",
                  run=run.id, cost_usd=run.cost_usd, duration_ms=run.duration_ms)
            self._finish(db, run, "done", "", conv)
        except Exception as exc:  # noqa: BLE001 - every failure is recorded on the run and shown to the user
            log.error("run %s failed: %s", run.id, exc, exc_info=True)
            if isinstance(exc, SQLAlchemyError):
                db.rollback()       # a database error poisons the session; usage set so far is lost with it
            audit(db, "run_finished", user_id=user.id, skill_id=tool.id, target=conv.title, outcome="failed",
                  run=run.id, error=str(exc)[:300])
            db.add(RunEvent(run_id=run.id, conversation_id=conv.id, kind="error", payload={"text": str(exc)[:500]}))
            self._finish(db, run, "failed", str(exc)[:1000], conv)

    def _finish(self, db: Session, run: Run, status: str, error: str, conv: Conversation | None = None) -> None:
        run.status, run.error, run.finished_at, run.token_hash = status, error, now(), None
        if conv is not None:
            conv.updated_at = now()
        db.add(RunEvent(run_id=run.id, conversation_id=run.conversation_id, kind="status", payload={"status": status}))
        db.commit()

    def _emitter(self, db: Session, run: Run, conv: Conversation, user: User, tool: Tool
                 ) -> Callable[[str, dict[str, Any]], None]:
        def emit(kind: str, payload: dict[str, Any]) -> None:
            if kind == "proposal":
                p = Proposal(conversation_id=conv.id, run_id=run.id, user_id=user.id, target=payload["target"],
                             body=payload["body"])
                db.add(p)
                db.flush()
                payload = {**payload, "id": p.id, "status": "pending"}
                audit(db, "proposal_drafted", user_id=user.id, skill_id=tool.id, target=payload["target"],
                      outcome="pending", proposal=p.id)
            if kind == "blocked":
                audit(db, "guard_blocked", user_id=user.id, skill_id=tool.id, target=conv.id, outcome="blocked",
                      tool=payload.get("tool", ""), text=payload.get("text", "")[:300])
            db.add(RunEvent(run_id=run.id, conversation_id=conv.id, kind=kind, payload=payload))
            db.commit()
        return emit


class WorkerPool:
    """One dispatcher per process claims a run whenever a slot is free and hands it to a slot thread, so an idle
    process makes one cheap query a second however many slots it has. A reaper fails runs whose worker died."""

    def __init__(self, s: Settings, registry: ToolRegistry, repos: dict[str, Repo], vault: Vault,
                 slots: int, worker_id: str | None = None, wake: threading.Event | None = None) -> None:
        self.slots = slots
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.executor = RunExecutor(s, registry, repos, vault, self.worker_id)
        self.wake = wake or threading.Event()
        self._free = threading.Semaphore(slots)
        self._pool = ThreadPoolExecutor(max_workers=slots, thread_name_prefix="run-slot")
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self.active = 0

    def start(self) -> None:
        for target, name in ((self._dispatch, "run-dispatcher"), (self._reap_loop, "run-reaper")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        log.info("worker pool started", extra={"worker_id": self.worker_id, "slots": self.slots})

    def stop(self, grace_s: float = 30.0) -> None:
        """Stop taking new runs and wait up to grace_s for running ones to finish."""
        self._stop.set()
        self.wake.set()
        for t in self._threads:
            t.join(timeout=5)
        deadline = time.monotonic() + grace_s
        while self.active and time.monotonic() < deadline:
            time.sleep(0.2)
        self._pool.shutdown(wait=False, cancel_futures=True)
        log.info("worker pool stopped", extra={"worker_id": self.worker_id, "still_running": self.active})

    def _dispatch(self) -> None:
        idle = IDLE_POLL_S[0]
        while not self._stop.is_set():
            if not self._free.acquire(timeout=1.0):
                continue                                  # every slot busy
            try:
                with SessionLocal() as db:
                    claimed = run_queue.claim_next(db, self.worker_id)
            except Exception:  # noqa: BLE001 - database blip: wait and retry
                log.warning("could not claim a run", exc_info=True)
                claimed = None
            if claimed is None:
                self._free.release()
                self.wake.wait(idle)
                self.wake.clear()
                idle = min(idle * 2, IDLE_POLL_S[1])
                continue
            idle = IDLE_POLL_S[0]
            with self._lock:
                self.active += 1
            self._pool.submit(self._run_slot, claimed)

    def _run_slot(self, claimed: run_queue.Claimed) -> None:
        try:
            self.executor.execute(claimed)
        except Exception:  # noqa: BLE001 - never let one run take a slot down
            log.exception("run %s crashed its slot", claimed.run_id)
        finally:
            with self._lock:
                self.active -= 1
            self._free.release()
            self.wake.set()                               # a slot is free: look for queued work now

    def _reap_loop(self) -> None:
        while not self._stop.wait(run_queue.HEARTBEAT_EVERY_S):
            try:
                with SessionLocal() as db:
                    reaped = run_queue.reap_stale(db)
                if reaped:
                    log.warning("failed %d run(s) whose worker stopped", len(reaped), extra={"runs": reaped})
            except Exception:  # noqa: BLE001
                log.warning("reaper pass failed", exc_info=True)
