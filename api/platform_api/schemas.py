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


class AdminUserIn(BaseModel):
    email: str = Field(max_length=200)
    name: str = Field(default="", max_length=200)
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
    description: str = Field(default="", max_length=300)
    skills: list[str] = []


class Decision(BaseModel):
    decision: str = Field(pattern="^(grant_user|grant_role|decline)$")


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


class DevLogin(BaseModel):
    email: str = Field(max_length=200)
    name: str = Field(default="", max_length=200)
