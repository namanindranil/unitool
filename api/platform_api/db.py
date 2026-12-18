"""Database models. SQLite for the pilot; set DATABASE_URL to Postgres for production."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


ROLES = ("member", "team_admin", "super_admin")
UNASSIGNED_TEAM = "Unassigned"


class Team(Base):
    """A group of users. Every user is in exactly one team; new users start in the system team "Unassigned"."""
    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str] = mapped_column(String(300), default="")
    system: Mapped[bool] = mapped_column(Boolean, default=False)     # "Unassigned": cannot be renamed or deleted
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    tools: Mapped[list[TeamTool]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class TeamTool(Base):
    """A grant: every member of the team may use the tool."""
    __tablename__ = "team_tools"
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True)
    tool_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    share_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # set when granted through a share


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    picture: Mapped[str] = mapped_column(String(500), default="")
    role: Mapped[str] = mapped_column(String(20), default="member")    # member | team_admin | super_admin
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    team: Mapped[Team] = relationship(lazy="selectin")
    extra_skills: Mapped[list[UserSkill]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def is_super_admin(self) -> bool:
        return self.role == "super_admin"

    @property
    def is_team_admin(self) -> bool:
        return self.role == "team_admin"


class BreakGlassAccount(Base):
    """Emergency sign-in for when Google sign-in is down. Created only with a command on the server."""
    __tablename__ = "break_glass_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))           # argon2id
    totp_secret_enc: Mapped[str] = mapped_column(Text)                # sealed by the vault
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_totp_step: Mapped[int] = mapped_column(Integer, default=0)   # a code is accepted once
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class UserSkill(Base):
    """A grant: one person may use the tool."""
    __tablename__ = "user_skills"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    skill_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    share_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # set when granted through a share


class ToolRow(Base):
    """A tool: owned by one team, runs its current published version, with its Claude access, model and caps."""
    __tablename__ = "tools"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)          # slug, e.g. "oncall"
    name: Mapped[str] = mapped_column(String(80))
    mark: Mapped[str] = mapped_column(String(4), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    owner_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="published")  # draft | published | archived
    everyone: Mapped[bool] = mapped_column(Boolean, default=False)         # open to every signed-in user
    claude_mode: Mapped[str] = mapped_column(String(12), default="org_key")   # org_key | user_login
    claude_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    claude_key_last4: Mapped[str] = mapped_column(String(8), default="")
    claude_key_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    default_model: Mapped[str] = mapped_column(String(60))
    allowed_models: Mapped[list] = mapped_column(JSON, default=list)       # other models a chat may switch to
    per_user_monthly_cap: Mapped[float] = mapped_column(Float, default=5.0)
    tool_monthly_cap: Mapped[float] = mapped_column(Float, default=40.0)
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draft_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # the version being edited
    kind: Mapped[str] = mapped_column(String(12), default="tool")          # tool | builder (the tool builder)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    owner_team: Mapped[Team] = relationship(lazy="selectin")


class ToolVersion(Base):
    """A frozen version of a tool: its manifest and every skill file. Never edited after it is published."""
    __tablename__ = "tool_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    tool_id: Mapped[str] = mapped_column(ForeignKey("tools.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    manifest: Mapped[dict] = mapped_column(JSON)           # skills, repos, connectors, tools, flags, prompts
    files: Mapped[dict] = mapped_column(JSON)              # relative path -> text
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (UniqueConstraint("tool_id", "number", name="uq_tool_versions_number"),)


class Connector(Base):
    """An MCP server tools may use. Builtin and host connectors are the platform's own; remote and package ones are
    requested by a team admin and reviewed by a super admin. Approved connectors are never edited: a new version is a
    new request with a new id, so a published tool version keeps the connector it was tested with."""
    __tablename__ = "connectors"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)          # the MCP server name, e.g. "linear"
    name: Mapped[str] = mapped_column(String(80))
    purpose: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(12))                          # builtin | host | remote | npm | pypi
    url: Mapped[str] = mapped_column(String(500), default="")              # remote
    package: Mapped[str] = mapped_column(String(200), default="")          # npm or pypi
    version: Mapped[str] = mapped_column(String(60), default="")
    integrity: Mapped[str] = mapped_column(String(200), default="")        # registry hash recorded at request
    credential_kind: Mapped[str] = mapped_column(String(8), default="none")   # none | header | env
    credential_name: Mapped[str] = mapped_column(String(80), default="")   # header or environment variable name
    credential_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_last4: Mapped[str] = mapped_column(String(8), default="")
    status: Mapped[str] = mapped_column(String(12), default="requested")   # requested | approved | rejected | retired
    discovered_tools: Mapped[list] = mapped_column(JSON, default=list)     # [{name, description, readOnly, destructive}]
    allowed_tools: Mapped[list] = mapped_column(JSON, default=list)        # tool names approved for use
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    inspect_error: Mapped[str] = mapped_column(String(500), default="")
    requested_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requested_for_team_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review_note: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ConnectorTeam(Base):
    """A connector approved for one team's tools."""
    __tablename__ = "connector_teams"
    connector_id: Mapped[str] = mapped_column(ForeignKey("connectors.id", ondelete="CASCADE"), primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True)


class ToolShare(Base):
    """An admin of the owning team offers a tool to a named admin of another team, who accepts or declines."""
    __tablename__ = "tool_shares"
    id: Mapped[int] = mapped_column(primary_key=True)
    tool_id: Mapped[str] = mapped_column(ForeignKey("tools.id", ondelete="CASCADE"), index=True)
    from_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    to_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    to_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(12), default="pending")    # pending | accepted | declined | revoked
    team_cap: Mapped[float | None] = mapped_column(Float, nullable=True)  # receiving admin may lower per-user cap
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SpendCap(Base):
    """A per-person monthly cap for one tool that overrides the tool's default."""
    __tablename__ = "spend_caps"
    tool_id: Mapped[str] = mapped_column(ForeignKey("tools.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    monthly_cap: Mapped[float] = mapped_column(Float)
    set_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CapRequest(Base):
    __tablename__ = "cap_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    tool_id: Mapped[str] = mapped_column(ForeignKey("tools.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    amount: Mapped[float] = mapped_column(Float)                        # the monthly cap asked for
    reason: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | granted | declined
    decided_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    user: Mapped[User] = relationship(lazy="selectin")


class ClaudeLogin(Base):
    """A user's own Claude login (a `claude setup-token` token), for tools that run on each user's login."""
    __tablename__ = "claude_logins"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    token_enc: Mapped[str] = mapped_column(Text)
    token_last4: Mapped[str] = mapped_column(String(8), default="")
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_error: Mapped[str] = mapped_column(String(300), default="")


class AccessRequest(Base):
    __tablename__ = "access_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    skill_id: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="pending")   # pending | granted | declined
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user: Mapped[User] = relationship(lazy="selectin")


class JiraCredential(Base):
    """A user's own Jira login, used only to post writes they approved."""
    __tablename__ = "jira_credentials"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str] = mapped_column(String(200))
    token_enc: Mapped[str] = mapped_column(Text)
    account_id: Mapped[str] = mapped_column(String(100), default="")
    display_name: Mapped[str] = mapped_column(String(200), default="")
    api_base: Mapped[str] = mapped_column(String(200), default="")     # site URL (classic token) or api.atlassian.com (scoped)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KaptureCredential(Base):
    """A user's own Kapture login, encrypted; runs log in to Kapture as this user."""
    __tablename__ = "kapture_credentials"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    username: Mapped[str] = mapped_column(String(200))
    password_enc: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ToolSetting(Base):
    """Admin overrides per tool (today: the model). Absent row = the manifest's model."""
    __tablename__ = "tool_settings"
    tool_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    model: Mapped[str] = mapped_column(String(60))
    updated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ToolSettingChange(Base):
    """History of admin changes to tool settings."""
    __tablename__ = "tool_setting_changes"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tool_id: Mapped[str] = mapped_column(String(40), index=True)
    field: Mapped[str] = mapped_column(String(30), default="model")
    old_value: Mapped[str] = mapped_column(String(60), default="")
    new_value: Mapped[str] = mapped_column(String(60))
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    skill_id: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200), default="New chat")
    claude_session_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Claude reports cost and tokens cumulatively for a resumed session; this keeps the running totals so each turn
    # can be charged only its own share: {"session": id, "cost": .., "input": .., "output": .., "cacheRead": .., "cacheWrite": ..}
    session_totals: Mapped[dict] = mapped_column(JSON, default=dict)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    model: Mapped[str] = mapped_column(String(60), default="")       # empty: the tool's default model
    mode: Mapped[str] = mapped_column(String(8), default="chat")      # chat | test (a draft) | build (the builder)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)   # text removed
    target_tool_id: Mapped[str | None] = mapped_column(String(40), nullable=True)   # the draft tested or built
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(12))              # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    skill_id: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(12), default="queued")   # queued | running | done | failed
    error: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    guard_blocks: Mapped[int] = mapped_column(Integer, default=0)
    code_shas: Mapped[dict] = mapped_column(JSON, default=dict)
    # Queue and worker bookkeeping (migration 0003)
    worker_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # Phase 2: which version ran, on whose Claude access, and the budget held for it while running
    tool_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    claude_mode: Mapped[str] = mapped_column(String(12), default="")
    budget_reserved_usd: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (
        Index("ix_runs_status_created", "status", "created_at"),
        # At most one queued or running turn per chat, enforced by the database for every API and worker process.
        Index("uq_runs_one_active_per_conversation", "conversation_id", unique=True,
              sqlite_where=text("status IN ('queued', 'running')"),
              postgresql_where=text("status IN ('queued', 'running')")),
    )


class RunEvent(Base):
    __tablename__ = "run_events"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    conversation_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(20))     # status | step | text | proposal | file | error
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Proposal(Base):
    __tablename__ = "proposals"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[str] = mapped_column(String(32))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30), default="jira_comment")
    target: Mapped[str] = mapped_column(String(40))               # issue key
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")   # pending | posted | discarded | failed
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Job(Base):
    """When a scheduled job last ran, so only one process runs it however many are up."""
    __tablename__ = "jobs"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_result: Mapped[dict] = mapped_column(JSON, default=dict)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(60))
    skill_id: Mapped[str] = mapped_column(String(40), default="")
    target: Mapped[str] = mapped_column(String(200), default="")
    outcome: Mapped[str] = mapped_column(String(30), default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class KbNote(Base):
    """A node of the platform knowledge graph (Obsidian-style note)."""
    __tablename__ = "kb_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True)     # e.g. code/PicklistServiceImpl
    title: Mapped[str] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(30), index=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")                          # longer markdown (seeded docs)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KbFact(Base):
    __tablename__ = "kb_facts"
    id: Mapped[int] = mapped_column(primary_key=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("kb_notes.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))            # code | business | tenant_server | seed
    text: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(20))     # code | jira | kapture | seed
    source_ref: Mapped[str] = mapped_column(String(300))     # path:line, CR-5840, UC958633, seed file
    repo: Mapped[str] = mapped_column(String(60), default="")
    commit_sha: Mapped[str] = mapped_column(String(40), default="")
    anchor: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default="active")   # active | stale | superseded | archived
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skill_id: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KbLink(Base):
    __tablename__ = "kb_links"
    from_id: Mapped[int] = mapped_column(ForeignKey("kb_notes.id", ondelete="CASCADE"), primary_key=True)
    to_id: Mapped[int] = mapped_column(ForeignKey("kb_notes.id", ondelete="CASCADE"), primary_key=True)
    rel: Mapped[str] = mapped_column(String(30), default="related")


_engine = None
SessionLocal = sessionmaker(expire_on_commit=False)

API_DIR = Path(__file__).resolve().parents[1]
BASELINE_REVISION = "0001"


class SchemaOutOfDate(RuntimeError):
    """The database schema does not match this version of the code."""


def init_db(url: str, migrate: bool = True, pool_size: int = 20, max_overflow: int = 10) -> None:
    """Connect, then bring the schema up to date (local and test) or check it is (staging and production, where
    migrations run as a separate deploy step so several containers never race to migrate)."""
    global _engine
    if _engine is not None:          # re-initialised (tests start the app many times): close the old pool
        _engine.dispose()
    if url.startswith("sqlite"):
        _engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(_engine, "connect")
        def _pragmas(conn, _):
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    else:
        # Size the pool to the process's concurrency (API request threads, or worker slots plus their heartbeats).
        # Across all processes the total must stay below Postgres max_connections, or go through RDS Proxy.
        _engine = create_engine(url, pool_size=pool_size, max_overflow=max_overflow, pool_timeout=10,
                                pool_pre_ping=True, pool_recycle=1800)
    SessionLocal.configure(bind=_engine)
    if migrate:
        upgrade_schema()
    else:
        current, head = schema_revisions()
        if current != head:
            raise SchemaOutOfDate(f"Database schema is at {current or 'nothing'}, this code needs {head}. "
                                  "Run: cd api && alembic upgrade head")


def _alembic_config():
    from alembic.config import Config
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "migrations"))
    return cfg


def schema_revisions() -> tuple[str | None, str | None]:
    """(revision the database is at, newest revision in the code)."""
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    assert _engine is not None, "init_db() first"
    with _engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    return current, ScriptDirectory.from_config(_alembic_config()).get_current_head()


def upgrade_schema() -> None:
    from alembic import command
    from sqlalchemy import inspect
    assert _engine is not None, "init_db() first"
    tables = set(inspect(_engine).get_table_names())
    cfg = _alembic_config()
    sqlite = _engine.dialect.name == "sqlite"
    with _engine.connect() as conn:
        if sqlite:
            # SQLite rebuilds a table to change its columns. With foreign keys on, dropping the old copy would
            # cascade-delete every row that references it, so migrations run with them off and are checked after.
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            conn.commit()
        with conn.begin():
            cfg.attributes["connection"] = conn
            if "users" in tables and "alembic_version" not in tables:
                # The pilot database predates migrations: add the columns it gained by hand, then mark it baseline.
                _add_pilot_columns(conn)
                command.stamp(cfg, BASELINE_REVISION)
            command.upgrade(cfg, "head")
        if sqlite:
            broken = conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()
            if broken:
                raise SchemaOutOfDate(f"foreign key check failed after migrating: {broken[:5]}")


def _add_pilot_columns(conn) -> None:
    from sqlalchemy import inspect
    insp = inspect(conn)
    wanted = {"conversations": {"session_totals": "JSON"}, "jira_credentials": {"api_base": "VARCHAR(200)"}}
    for table, cols in wanted.items():
        have = {c["name"] for c in insp.get_columns(table)}
        for col, typ in cols.items():
            if col not in have:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {typ}"))


def audit(db, action: str, user_id: int | None = None, skill_id: str = "", target: str = "", outcome: str = "",
          **detail) -> None:
    db.add(Audit(action=action, user_id=user_id, skill_id=skill_id, target=target, outcome=outcome, detail=detail))
