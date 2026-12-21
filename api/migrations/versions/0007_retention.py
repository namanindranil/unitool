"""Retention: chats lose their text after a set time, run logs and old audit entries are deleted.

- conversations.purged_at: when a chat's text was removed (its usage and cost are kept).
- jobs: when a scheduled job last ran, so only one process runs it.
- Postgres: audit entries stay append-only, except that the retention job may delete entries older than a year
  (never younger, whatever it is configured to do), and only inside a transaction that opts in with
  SET LOCAL unitool.audit_retention = 'on'.

Revision ID: 0007
Revises: 0006
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_conversations_updated_at", "conversations", ["updated_at"])
    op.create_table(
        "jobs",
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_result", sa.JSON(), nullable=False, server_default="{}"),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            CREATE OR REPLACE FUNCTION audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'DELETE' AND current_setting('unitool.audit_retention', true) = 'on'
                   AND OLD.at < now() - interval '365 days' THEN
                    RETURN OLD;
                END IF;
                RAISE EXCEPTION 'audit records are append-only';
            END $$
        """)


def downgrade() -> None:
    raise NotImplementedError("0007 is not reversible: restore from a backup taken before upgrading.")
