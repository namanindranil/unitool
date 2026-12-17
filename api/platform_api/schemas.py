"""Request bodies. Validation limits live here so every entry point enforces the same ones."""
from __future__ import annotations

from pydantic import BaseModel, Field


class NewConversation(BaseModel):
    skillId: str = Field(max_length=40)
    text: str = Field(min_length=1, max_length=20000)


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


class Approve(BaseModel):
    body: str | None = Field(default=None, max_length=30000)


class JiraConnect(BaseModel):
    email: str = Field(max_length=200)
    token: str = Field(min_length=10, max_length=500)


class KaptureConnect(BaseModel):
    username: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=500)


ROLE_PATTERN = "^(member|team_admin|super_admin)$"


class AdminUserIn(BaseModel):
    email: str = Field(max_length=200)
    name: str = Field(default="", max_length=200)
    teamId: int | None = None
    role: str = Field(default="member", pattern=ROLE_PATTERN)


class AdminUserPatch(BaseModel):
    teamId: int | None = None
    role: str | None = Field(default=None, pattern=ROLE_PATTERN)
    disabled: bool | None = None
    extraSkills: list[str] | None = None


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    tools: list[str] = []


class TeamPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    tools: list[str] | None = None


class MemberIn(BaseModel):
    userId: int


class Decision(BaseModel):
    decision: str = Field(pattern="^(grant_user|grant_team|decline)$")


class ToolModelIn(BaseModel):
    model: str = Field(max_length=60)


class KbSearchIn(BaseModel):
    query: str = Field(max_length=500)
    limit: int = 5


class KbGetIn(BaseModel):
    title: str = Field(max_length=200)


class KbProposeIn(BaseModel):
    note_type: str = Field(max_length=40)
    note_title: str = Field(max_length=200)
    fact: str = Field(default="", max_length=2000)
    source: str = Field(default="", max_length=300)
    anchor: str = Field(default="", max_length=200)
    links: list[str] = []
    tenant: str = Field(default="", max_length=100)
    server: str = Field(default="", max_length=100)


class KbNotePatch(BaseModel):
    summary: str | None = Field(default=None, max_length=5000)
    archived: bool | None = None


class KbFactPatch(BaseModel):
    status: str = Field(pattern="^(active|archived)$")


class BreakGlassLogin(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=500)
    code: str = Field(min_length=6, max_length=10)


class DevLogin(BaseModel):
    email: str = Field(max_length=200)
    name: str = Field(default="", max_length=200)
