"""Permission rules, and a sweep that every admin route refuses non-admins."""
import re

import pytest
from fastapi.routing import APIRoute


def api_routes(routes):
    """Every APIRoute, including those inside included routers (FastAPI wraps them since 0.16x)."""
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router"):
            yield from api_routes(r.original_router.routes)


def _user(**kw):
    from platform_api.db import Team, User
    team = kw.pop("team", None) or Team(id=kw.pop("team_id", 10), name="Ops", system=False)
    team.tools = kw.pop("team_tools", [])
    u = User(id=kw.pop("id", 1), email="u@unicommerce.com", name="U", role=kw.pop("role", "member"),
             disabled=kw.pop("disabled", False), team_id=team.id)
    u.team = team
    u.extra_skills = []
    return u


def test_policy_rules():
    from platform_api.db import Conversation, Proposal
    from platform_api.policy import Action, can
    member, admin, gone = _user(), _user(id=2, role="super_admin"), _user(id=3, role="super_admin", disabled=True)
    assert can(admin, Action.ADMIN_USERS) and not can(member, Action.ADMIN_USERS)
    assert not can(gone, Action.ADMIN_USERS)                      # disabled admins can do nothing
    own = Conversation(user_id=1, skill_id="qna", archived=False)
    other = Conversation(user_id=2, skill_id="qna", archived=False)
    archived = Conversation(user_id=1, skill_id="qna", archived=True)
    assert can(member, Action.CONVERSATION_READ, own)
    assert not can(member, Action.CONVERSATION_READ, other) and not can(admin, Action.CONVERSATION_READ, own)
    assert not can(member, Action.CONVERSATION_WRITE, archived)
    assert not can(member, Action.CONVERSATION_READ, None)
    assert can(member, Action.PROPOSAL_DECIDE, Proposal(user_id=1)) and not can(member, Action.PROPOSAL_DECIDE, Proposal(user_id=2))
    assert can(admin, Action.TOOL_USE, "sonic", tool_ids=["sonic"])
    assert not can(member, Action.TOOL_USE, "sonic", tool_ids=["sonic"])
    assert not can(admin, Action.TOOL_USE, "nope", tool_ids=["sonic"])


def test_require_hides_other_peoples_objects():
    from fastapi import HTTPException

    from platform_api.db import Conversation
    from platform_api.policy import Action, require
    with pytest.raises(HTTPException) as e:
        require(_user(), Action.CONVERSATION_READ, Conversation(user_id=9, archived=False))
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        require(_user(), Action.ADMIN_TOOLS)
    assert e.value.status_code == 403


def test_every_admin_route_refuses_members(app, client_for):
    member = client_for("plain-member@unicommerce.com")
    routes = [r for r in api_routes(app.routes) if r.path.startswith("/api/admin")]
    assert len(routes) >= 20
    for r in routes:
        path = re.sub(r"\{[^}]+\}", "1", r.path)
        for method in r.methods:
            res = member.request(method, path, json={})
            assert res.status_code == 403, f"{method} {r.path} returned {res.status_code}"


def test_every_api_route_requires_sign_in(app):
    from fastapi.testclient import TestClient
    open_paths = {"/healthz", "/readyz"}
    with TestClient(app) as anon:
        for r in api_routes(app.routes):
            if r.path in open_paths or not r.path.startswith("/api/"):
                continue
            path = re.sub(r"\{[^}]+\}", "1", r.path)
            for method in r.methods:
                assert anon.request(method, path, json={}).status_code in (401, 403), f"{method} {r.path}"
