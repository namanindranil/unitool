"""The tool builder and reviewed connectors.

- tools.draft_version_id: the version being edited (published_at is empty until it is published).
- tools.kind: tool, or builder for the tool builder itself.
- connectors, connector_teams: MCP servers tools may use, requested by team admins and approved per team.
- conversations.mode and target_tool_id: private test chats on a draft, and builder chats.

Revision ID: 0006
Revises: 0005
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tools") as batch:
        batch.add_column(sa.Column("draft_version_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("kind", sa.String(12), nullable=False, server_default="tool"))
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("mode", sa.String(8), nullable=False, server_default="chat"))
        batch.add_column(sa.Column("target_tool_id", sa.String(40), nullable=True))
    op.create_table(
        "connectors",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False, server_default=""),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("url", sa.String(500), nullable=False, server_default=""),
        sa.Column("package", sa.String(200), nullable=False, server_default=""),
        sa.Column("version", sa.String(60), nullable=False, server_default=""),
        sa.Column("integrity", sa.String(200), nullable=False, server_default=""),
        sa.Column("credential_kind", sa.String(8), nullable=False, server_default="none"),
        sa.Column("credential_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("credential_enc", sa.Text(), nullable=True),
        sa.Column("credential_last4", sa.String(8), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="requested"),
        sa.Column("discovered_tools", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("allowed_tools", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("inspected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("inspect_error", sa.String(500), nullable=False, server_default=""),
        sa.Column("requested_by", sa.Integer(), nullable=True),
        sa.Column("requested_for_team_id", sa.Integer(), nullable=True),
        sa.Column("reviewed_by", sa.Integer(), nullable=True),
        sa.Column("review_note", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "connector_teams",
        sa.Column("connector_id", sa.String(40), sa.ForeignKey("connectors.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("team_id", sa.Integer(), sa.ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True),
    )


def downgrade() -> None:
    raise NotImplementedError("0006 is not reversible: restore from a backup taken before upgrading.")
