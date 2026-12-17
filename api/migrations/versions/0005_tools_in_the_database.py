"""Tools in the database: versions with their files, per-tool Claude access, models and caps, sharing between
teams, per-person caps and requests, users' own Claude logins.

The existing tools are imported from tools/*.yaml by the application on first start (services/tool_import.py),
because their skill files live in the repository, not in the database.

Revision ID: 0005
Revises: 0004
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tools",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("mark", sa.String(4), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("owner_team_id", sa.Integer(), sa.ForeignKey("teams.id"), nullable=False, index=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="published"),
        sa.Column("everyone", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("claude_mode", sa.String(12), nullable=False, server_default="org_key"),
        sa.Column("claude_key_enc", sa.Text(), nullable=True),
        sa.Column("claude_key_last4", sa.String(8), nullable=False, server_default=""),
        sa.Column("claude_key_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("default_model", sa.String(60), nullable=False),
        sa.Column("allowed_models", sa.JSON(), nullable=False),
        sa.Column("per_user_monthly_cap", sa.Float(), nullable=False, server_default="5"),
        sa.Column("tool_monthly_cap", sa.Float(), nullable=False, server_default="40"),
        sa.Column("current_version_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "tool_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tool_id", sa.String(40), sa.ForeignKey("tools.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("files", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tool_id", "number", name="uq_tool_versions_number"),
    )
    op.create_table(
        "tool_shares",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tool_id", sa.String(40), sa.ForeignKey("tools.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("from_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("to_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("to_team_id", sa.Integer(), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("team_cap", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "spend_caps",
        sa.Column("tool_id", sa.String(40), sa.ForeignKey("tools.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("monthly_cap", sa.Float(), nullable=False),
        sa.Column("set_by", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "cap_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tool_id", sa.String(40), sa.ForeignKey("tools.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("decided_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "claude_logins",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("token_enc", sa.Text(), nullable=False),
        sa.Column("token_last4", sa.String(8), nullable=False, server_default=""),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_error", sa.String(300), nullable=False, server_default=""),
    )
    op.add_column("team_tools", sa.Column("share_id", sa.Integer(), nullable=True))
    op.add_column("user_skills", sa.Column("share_id", sa.Integer(), nullable=True))
    op.add_column("conversations", sa.Column("model", sa.String(60), nullable=False, server_default=""))
    op.add_column("runs", sa.Column("tool_version_id", sa.Integer(), nullable=True))
    op.add_column("runs", sa.Column("claude_mode", sa.String(12), nullable=False, server_default=""))
    op.add_column("runs", sa.Column("budget_reserved_usd", sa.Float(), nullable=False, server_default="0"))
    op.create_index("ix_runs_skill_user_created", "runs", ["skill_id", "user_id", "created_at"])


def downgrade() -> None:
    raise NotImplementedError("0005 is not reversible: restore from a backup taken before upgrading.")
