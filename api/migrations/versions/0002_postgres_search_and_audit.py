"""Postgres: full-text search index for the knowledge base, and an append-only audit table.

On SQLite (local pilot and tests) the knowledge base uses an FTS5 table created at start-up instead, and the audit
table is append-only by convention.

Revision ID: 0002
Revises: 0001
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    # 'simple' configuration: no stemming, so codes such as PO-1234 or saleOrderItem match exactly.
    op.execute("""
        CREATE TABLE kb_search (
            slug VARCHAR(200) PRIMARY KEY,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            tsv tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('simple', coalesce(title, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(content, '')), 'B')
            ) STORED
        )
    """)
    op.execute("CREATE INDEX ix_kb_search_tsv ON kb_search USING GIN (tsv)")
    # Audit rows can be added, never changed or removed, by anyone using the application's connection.
    op.execute("""
        CREATE FUNCTION audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit records are append-only';
        END $$
    """)
    op.execute("""
        CREATE TRIGGER audit_no_update_or_delete BEFORE UPDATE OR DELETE ON audit
        FOR EACH ROW EXECUTE FUNCTION audit_append_only()
    """)
    op.execute("CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit "
               "FOR EACH STATEMENT EXECUTE FUNCTION audit_append_only()")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER IF EXISTS audit_no_truncate ON audit")
    op.execute("DROP TRIGGER IF EXISTS audit_no_update_or_delete ON audit")
    op.execute("DROP FUNCTION IF EXISTS audit_append_only()")
    op.execute("DROP TABLE IF EXISTS kb_search")
