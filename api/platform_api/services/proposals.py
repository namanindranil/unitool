"""Drafts a run proposes, which only the chat's owner can approve:
- jira_comment: posted under their own Jira account;
- git_push: the chat's branch pushed through this machine's git login, exactly the commit shown, never forced;
- kb_fact: a fact only the user stated in the chat, saved to the knowledge base as stated by them;
- oncall_save: a ticket's fix, saved to the uniware-oncall graph."""
from __future__ import annotations

import json
import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from platform_api import jira as jira_api
from platform_api.config import Settings
from platform_api.db import Conversation, JiraCredential, Proposal, RunEvent, User, audit, now
from platform_api.policy import Action, require
from platform_api.presenters import proposal_out
from platform_api.security import Vault
from platform_api.tools import Tool

ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9]{1,9}-\d{1,7}")


def _pending(db: Session, user: User, pid: str) -> tuple[Proposal, Conversation]:
    p = db.get(Proposal, pid)
    require(user, Action.PROPOSAL_DECIDE, p)
    assert p is not None
    if p.status != "pending":
        raise HTTPException(409, f"This draft is already {p.status}")
    conv = db.get(Conversation, p.conversation_id)
    if conv is None:
        raise HTTPException(404, "Draft not found")
    return p, conv


def approve(db: Session, s: Settings, vault: Vault, tools: dict[str, Tool], user: User, pid: str,
            edited_body: str | None) -> dict[str, Any]:
    p, conv = _pending(db, user, pid)
    if conv.skill_id not in tools:
        raise HTTPException(404, "Unknown tool")
    require(user, Action.TOOL_USE, conv.skill_id, tool_ids=tools)
    if p.kind == "git_push":
        return _push(db, s, user, p, conv)
    if p.kind == "kb_fact":
        return _save_fact(db, user, p, conv)
    if p.kind == "oncall_save":
        return _save_oncall(db, user, p, conv, tools[conv.skill_id])
    cred = db.get(JiraCredential, user.id)
    if cred is None:
        raise HTTPException(412, "Connect your Jira account first (Connections page)")
    if not ISSUE_KEY.fullmatch(p.target):
        raise HTTPException(400, "Draft has an invalid issue key")
    text = edited_body if edited_body is not None else p.body
    edited = edited_body is not None and edited_body != p.body
    try:
        result = jira_api.post_comment(s.jira_site, cred.email, vault.open(cred.token_enc), p.target,
                                       jira_api.md_to_wiki(text), base=cred.api_base or "")
    except Exception as exc:  # noqa: BLE001 - Jira's error text is shown to the user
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
    return proposal_out(p)


def _decided(db: Session, p: Proposal, status: str, result: dict[str, Any]) -> None:
    p.status, p.result, p.decided_at = status, result, now()
    db.add(RunEvent(run_id=p.run_id, conversation_id=p.conversation_id, kind="proposal_update",
                    payload={"id": p.id, "status": status, "result": result}))


def _push(db: Session, s: Settings, user: User, p: Proposal, conv: Conversation) -> dict[str, Any]:
    from platform_api.services import code_workspace as ws
    meta = dict(p.result or {})
    path = ws.folder(s, conv.id, str(meta.get("repo", "")))
    try:
        result = ws.push(path, str(meta.get("branch", "")), str(meta.get("sha", "")), str(meta.get("base", "")))
    except (ws.GitError, HTTPException) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        p.result = {**meta, "error": str(detail)[:500]}
        audit(db, "git_push_failed", user_id=user.id, skill_id=conv.skill_id, target=str(meta.get("branch")),
              outcome="failed", proposal=p.id, error=str(detail)[:300])
        db.commit()
        raise HTTPException(502, f"The push did not go through: {str(detail)[:300]}") from exc
    _decided(db, p, "posted", {**meta, **result})
    audit(db, "git_pushed", user_id=user.id, skill_id=conv.skill_id, target=result["branch"], outcome="posted",
          proposal=p.id, sha=result["sha"], repo=meta.get("repo"))
    db.commit()
    return proposal_out(p)


def _save_fact(db: Session, user: User, p: Proposal, conv: Conversation) -> dict[str, Any]:
    from platform_api import knowledge
    from platform_api.runner import catalog_server_names
    fact = json.loads(p.body)
    ctx = knowledge.RunCtx(run_id=p.run_id, user_id=user.id, conversation_id=conv.id, skill_id=conv.skill_id,
                           repos={}, catalog=set(catalog_server_names()))
    try:
        res = knowledge.propose(db, ctx, **fact, confirmed_by=user)
    except knowledge.KbReject as exc:
        db.rollback()
        raise HTTPException(422, f"Not saved: {exc}") from exc
    _decided(db, p, "posted", {"note": res["note"], "message": res["message"]})
    audit(db, "kb_saved", user_id=user.id, skill_id=conv.skill_id, target=res["note"], outcome=res["status"],
          source="user", proposal=p.id)
    db.commit()
    return proposal_out(p)


def _save_oncall(db: Session, user: User, p: Proposal, conv: Conversation, tool: Tool) -> dict[str, Any]:
    from platform_api import knowledge, oncall_graph
    if tool.oncall_graph != "readwrite":
        raise HTTPException(403, f"{tool.name} may no longer save to the on-call graph")
    ctx = knowledge.RunCtx(run_id=p.run_id, user_id=user.id, conversation_id=conv.id, skill_id=conv.skill_id)
    try:
        res = oncall_graph.save(db, ctx, **json.loads(p.body))
    except knowledge.KbReject as exc:
        db.rollback()
        raise HTTPException(422, f"Not saved: {exc}") from exc
    _decided(db, p, "posted", res)
    audit(db, "oncall_saved", user_id=user.id, skill_id=conv.skill_id, target=res["issue"], outcome="saved",
          source=p.target, proposal=p.id)
    db.commit()
    return proposal_out(p)


def discard(db: Session, user: User, pid: str) -> dict[str, Any]:
    p, conv = _pending(db, user, pid)
    p.status, p.decided_at = "discarded", now()
    audit(db, "proposal_discarded", user_id=user.id, skill_id=conv.skill_id, target=p.target, outcome="discarded",
          proposal=p.id)
    db.commit()
    return proposal_out(p)
