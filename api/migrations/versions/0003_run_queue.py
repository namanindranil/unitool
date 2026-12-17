"""Run queue in the database: worker id, heartbeat, run token hash, and one active turn per chat.

Revision ID: 0003
Revises: 0002
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE = sa.text("status IN ('queued', 'running')")


def upgrade() -> None:
    # Turns left queued or running by an older version can never finish: close them before the unique index.
    op.execute("UPDATE runs SET status = 'failed', error = 'the platform was upgraded during this run' "
               "WHERE status IN ('queued', 'running')")
    with op.batch_alter_table("runs") as batch:
        batch.add_column(sa.Column("worker_id", sa.String(80), nullable=True))
        batch.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("token_hash", sa.String(64), nullable=True))
        batch.create_index("ix_runs_token_hash", ["token_hash"])
        batch.create_index("ix_runs_status_created", ["status", "created_at"])
    op.create_index("uq_runs_one_active_per_conversation", "runs", ["conversation_id"], unique=True,
                    sqlite_where=ACTIVE, postgresql_where=ACTIVE)


def downgrade() -> None:
    op.drop_index("uq_runs_one_active_per_conversation", table_name="runs")
    with op.batch_alter_table("runs") as batch:
        batch.drop_index("ix_runs_status_created")
        batch.drop_index("ix_runs_token_hash")
        batch.drop_column("token_hash")
        batch.drop_column("heartbeat_at")
        batch.drop_column("worker_id")
