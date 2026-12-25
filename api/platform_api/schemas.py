"""Request bodies. Validation limits live here so every entry point enforces the same ones."""
from __future__ import annotations

from pydantic import BaseModel, Field


class NewConversation(BaseModel):
    skillId: str = Field(max_length=40)
    text: str = Field(min_length=1, max_length=20000)
    model: str = Field(default="", max_length=60)      # one of the tool's models; empty: the tool's default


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


class ClaudeTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=500)


class ToolKeyIn(BaseModel):
    key: str = Field(min_length=20, max_length=500)


class CapRequestIn(BaseModel):
    amount: float = Field(gt=0, le=10_000)          # the monthly cap asked for, in US dollars
    reason: str = Field(default="", max_length=300)


class CapDecisionIn(BaseModel):
    grant: bool
    amount: float | None = Field(default=None, gt=0, le=10_000)


class UserCapIn(BaseModel):
    monthlyCap: float | None = Field(default=None, ge=0, le=10_000)    # None: back to the tool's default
    reason: str = Field(default="", max_length=300)


class ToolSettingsIn(BaseModel):
    defaultModel: str | None = Field(default=None, max_length=60)
    allowedModels: list[str] | None = None
    claudeMode: str | None = Field(default=None, max_length=12)
    perUserCap: float | None = None
    toolCap: float | None = None
    everyone: bool | None = None


class GrantIn(BaseModel):
    on: bool


class ShareIn(BaseModel):
    toTeamId: int | None = None            # the team; its only admin receives it
    toUserId: int | None = None            # or the chosen admin, when the team has several


class ShareDecisionIn(BaseModel):
    accept: bool


class ShareCapIn(BaseModel):
    teamCap: float | None = Field(default=None, ge=0, le=10_000)


class ChatModelIn(BaseModel):
    model: str = Field(max_length=60)


class ConnectorRequestIn(BaseModel):
    id: str = Field(max_length=40)
    name: str = Field(default="", max_length=80)
    purpose: str = Field(min_length=1, max_length=2000)
    kind: str = Field(pattern="^(remote|npm|pypi)$")
    url: str = Field(default="", max_length=500)
    package: str = Field(default="", max_length=200)
    version: str = Field(default="", max_length=60)
    credentialKind: str = Field(default="none", pattern="^(none|header|env)$")
    credentialName: str = Field(default="", max_length=80)


class ConnectorApproveIn(BaseModel):
    teamIds: list[int]
    allowedTools: list[str]
    note: str = Field(default="", max_length=500)


class ConnectorRejectIn(BaseModel):
    note: str = Field(default="", max_length=500)


class SecretIn(BaseModel):
    value: str | None = Field(default=None, max_length=4000)


class NewToolIn(BaseModel):
    id: str = Field(max_length=40)
    name: str = Field(min_length=1, max_length=80)
    mark: str = Field(default="", max_length=4)
    description: str = Field(default="", max_length=500)
    teamId: int | None = None              # super admins only; team admins create for their own team


class DraftIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    mark: str | None = Field(default=None, max_length=4)
    description: str | None = Field(default=None, max_length=500)
    starterPrompts: list[str] | None = None
    knowledge: str | None = Field(default=None, max_length=12)
    effort: str | None = Field(default=None, max_length=12)
    recommendedModel: str | None = Field(default=None, max_length=60)
    attachments: bool | None = None
    atlassianRead: bool | None = None
    proposals: list[str] | None = None
    connectors: list[str] | None = None


class FileIn(BaseModel):
    path: str = Field(min_length=1, max_length=300)
    content: str = Field(max_length=1_000_000)


class PublishIn(BaseModel):
    grantTeam: bool = False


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


class OncallSearchIn(BaseModel):
    query: str = Field(max_length=2000)
    module: str = Field(default="", max_length=60)
    sub_module: str = Field(default="", max_length=60)
    tenant: str = Field(default="", max_length=100)
    limit: int = 5
    include_unconfirmed: bool = False


class OncallGetIn(BaseModel):
    issue_id: str = Field(max_length=20)


class OncallSaveIn(BaseModel):
    ticket_id: str = Field(max_length=20)
    module: str = Field(max_length=60)
    sub_module: str = Field(max_length=60)
    issue: str = Field(max_length=200)
    steps: str = Field(max_length=4000)
    symptoms: str = Field(default="", max_length=2000)
    cause: str = Field(default="", max_length=2000)
    who: str = Field(default="", max_length=200)
    tenant: str = Field(default="", max_length=100)
    ticket_date: str = Field(default="", max_length=30)
    ticket_status: str = Field(default="", max_length=40)
    issue_id: str = Field(default="", max_length=20)
    solution_id: str = Field(default="", max_length=20)
    force_new: bool = False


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
