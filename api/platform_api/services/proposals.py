"""Drafts a run proposes (Jira comments). Posting one is the only write to an outside system, and it is always made
by the approving user with their own Jira credentials."""
from __future__ import annotations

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


def discard(db: Session, user: User, pid: str) -> dict[str, Any]:
    p, conv = _pending(db, user, pid)
    p.status, p.decided_at = "discarded", now()
    audit(db, "proposal_discarded", user_id=user.id, skill_id=conv.skill_id, target=p.target, outcome="discarded",
          proposal=p.id)
    db.commit()
    return proposal_out(p)
