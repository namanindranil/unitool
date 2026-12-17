"""Connectors: team admins request them; super admins inspect, approve per team, reject, retire and set credentials."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from platform_api.config import Settings
from platform_api.db import User
from platform_api.deps import allowed, current_user, get_db, settings, vault
from platform_api.policy import Action, require
from platform_api.schemas import ConnectorApproveIn, ConnectorRejectIn, ConnectorRequestIn, SecretIn
from platform_api.security import Vault
from platform_api.services import connector_admin

router = APIRouter(prefix="/api/connectors", tags=["connectors"])
reviewer = allowed(Action.ADMIN_TOOLS)


@router.get("")
def list_connectors(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    require(user, Action.CONNECTOR_REQUEST)
    return connector_admin.visible(db, user)


@router.post("")
def request_connector(body: ConnectorRequestIn, user: User = Depends(current_user),
                      db: Session = Depends(get_db)) -> dict:
    require(user, Action.CONNECTOR_REQUEST)
    return connector_admin.request(db, user, body.model_dump())


@router.post("/{cid}/inspect")
def inspect(cid: str, user: User = Depends(reviewer), db: Session = Depends(get_db),
            s: Settings = Depends(settings), v: Vault = Depends(vault)) -> dict:
    return connector_admin.inspect(db, s, v, user, cid)


@router.post("/{cid}/approve")
def approve(cid: str, body: ConnectorApproveIn, user: User = Depends(reviewer), db: Session = Depends(get_db)) -> dict:
    return connector_admin.approve(db, user, cid, body.teamIds, body.allowedTools, body.note)


@router.post("/{cid}/reject")
def reject(cid: str, body: ConnectorRejectIn, user: User = Depends(reviewer), db: Session = Depends(get_db)) -> dict:
    return connector_admin.reject(db, user, cid, body.note)


@router.post("/{cid}/retire")
def retire(cid: str, user: User = Depends(reviewer), db: Session = Depends(get_db)) -> dict:
    return connector_admin.retire(db, user, cid)


@router.put("/{cid}/credential")
def set_credential(cid: str, body: SecretIn, user: User = Depends(reviewer), db: Session = Depends(get_db),
                   v: Vault = Depends(vault)) -> dict:
    return connector_admin.set_credential(db, v, user, cid, body.value)
