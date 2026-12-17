"""Background workers: one turn at a time per conversation, events written to the database as they happen."""
from __future__ import annotations

import logging
import queue
import secrets
import threading
import traceback

from platform_api import knowledge
from platform_api.config import Settings
from platform_api.db import (
    Conversation,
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
from platform_api.repos import Repo
from platform_api.runner import RunError, catalog_server_names, run_turn
from platform_api.security import Vault
from platform_api.tools import Tool as Skill

log = logging.getLogger("platform.worker")
RUN_TOKENS: dict[str, knowledge.RunCtx] = {}      # per-run token -> context, for the internal knowledge API


def session_totals(res) -> dict:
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


def turn_usage(prev: dict, res) -> tuple[dict, dict]:
    """This turn's own usage = session totals now minus totals after the previous turn of the same session."""
    now_ = session_totals(res)
    same = bool(prev) and prev.get("session") == now_["session"]
    keys = ("cost", "input", "output", "cacheRead", "cacheWrite")
    delta = {k: max(0, now_[k] - (prev.get(k, 0) if same else 0)) for k in keys}
    delta["cost"] = round(delta["cost"], 6)
    return delta, now_


class Worker:
    def __init__(self, s: Settings, skills: dict[str, Skill], repos: dict[str, Repo]):
        self.s, self.skills, self.repos = s, skills, repos
        self.q: queue.Queue[str] = queue.Queue()
        self.busy: set[str] = set()          # conversation ids with a queued or running turn
        self.lock = threading.Lock()

    def start(self) -> None:
        for n in range(self.s.workers):
            threading.Thread(target=self._loop, name=f"run-worker-{n}", daemon=True).start()

    def is_busy(self, conversation_id: str) -> bool:
        with self.lock:
            return conversation_id in self.busy

    def submit(self, run_id: str, conversation_id: str) -> bool:
        with self.lock:
            if conversation_id in self.busy:
                return False
            self.busy.add(conversation_id)
        self.q.put(run_id)
        return True

    def _loop(self) -> None:
        while True:
            run_id = self.q.get()
            try:
                self._process(run_id)
            except Exception:  # noqa: BLE001
                log.exception("run %s crashed", run_id)
            finally:
                self.q.task_done()

    def _process(self, run_id: str) -> None:
        db = SessionLocal()
        run = db.get(Run, run_id)
        conv = db.get(Conversation, run.conversation_id)
        user = db.get(User, run.user_id)
        skill = self.skills[run.skill_id]
        from dataclasses import replace as _replace

        from platform_api.db import ToolSetting
        override = db.get(ToolSetting, skill.id)
        if override and override.model:
            skill = _replace(skill, model=override.model)
        prompt_msg = db.query(Message).filter_by(run_id=run_id, role="user").one()

        def emit(kind: str, payload: dict) -> None:
            if kind == "proposal":
                p = Proposal(conversation_id=conv.id, run_id=run.id, user_id=user.id, target=payload["target"],
                             body=payload["body"])
                db.add(p)
                db.flush()
                payload = {**payload, "id": p.id, "status": "pending"}
                audit(db, "proposal_drafted", user_id=user.id, skill_id=skill.id, target=payload["target"],
                      outcome="pending", proposal=p.id)
            if kind == "blocked":
                audit(db, "guard_blocked", user_id=user.id, skill_id=skill.id, target=conv.id, outcome="blocked",
                      tool=payload.get("tool", ""), text=payload.get("text", "")[:300])
            db.add(RunEvent(run_id=run.id, conversation_id=conv.id, kind=kind, payload=payload))
            db.commit()

        run.status, run.started_at = "running", now()
        db.commit()
        emit("status", {"status": "running"})
        workdir = self.s.data_dir / "conversations" / conv.id
        token = secrets.token_urlsafe(24)
        RUN_TOKENS[token] = knowledge.RunCtx(run_id=run.id, user_id=user.id, conversation_id=conv.id, skill_id=skill.id,
                                             repos={n: self.repos[n] for n in skill.repos},
                                             catalog=set(catalog_server_names()))
        kcred = db.get(KaptureCredential, user.id) if "kapture" in skill.mcp_servers else None
        kapture_login = (kcred.username, Vault(self.s.enc_key).open(kcred.password_enc)) if kcred else None
        try:
            known = knowledge.prefetch(db, f"{conv.title}\n{prompt_msg.content}")
            res, shas, files = run_turn(s=self.s, skill=skill, repos=self.repos, workdir=workdir,
                                        prompt=prompt_msg.content, user_name=user.name, user_email=user.email,
                                        resume=conv.claude_session_id, emit=emit, known=known, run_token=token,
                                        kapture_login=kapture_login)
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
                raise RunError(res.error or "the run failed")
            db.add(Message(conversation_id=conv.id, role="assistant", content=res.final_text, run_id=run.id))
            run.status = "done"
            audit(db, "run_finished", user_id=user.id, skill_id=skill.id, target=conv.title, outcome="done",
                  run=run.id, cost_usd=run.cost_usd, duration_ms=run.duration_ms)
        except Exception as exc:  # noqa: BLE001
            run.status, run.error = "failed", str(exc)[:1000]
            log.error("run %s failed: %s\n%s", run_id, exc, traceback.format_exc())
            audit(db, "run_finished", user_id=user.id, skill_id=skill.id, target=conv.title, outcome="failed",
                  run=run.id, error=str(exc)[:300])
            db.add(RunEvent(run_id=run.id, conversation_id=conv.id, kind="error", payload={"text": str(exc)[:500]}))
        finally:
            RUN_TOKENS.pop(token, None)
            run.finished_at = now()
            conv.updated_at = now()
            db.commit()
            emit("status", {"status": run.status})
            db.close()
            with self.lock:
                self.busy.discard(conv.id)
