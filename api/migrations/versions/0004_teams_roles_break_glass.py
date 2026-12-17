"""Teams and roles replace roles-as-groups and the admin flag; break-glass accounts.

- Every role becomes a team with the same tools. A system team "Unassigned" holds everyone else.
- users.role: member | team_admin | super_admin. Today's admins become super admins.
- break_glass_accounts: emergency sign-in when Google is down.

On SQLite the users table is rebuilt to drop the old columns; db.upgrade_schema runs SQLite migrations with
foreign keys off, so the rebuild cannot cascade into chats, and checks foreign keys afterwards.

Revision ID: 0004
Revises: 0003
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "teams",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("description", sa.String(300), nullable=False, server_default=""),
        sa.Column("system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "team_tools",
        sa.Column("team_id", sa.Integer(), sa.ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tool_id", sa.String(40), primary_key=True),
    )
    teams = sa.table("teams", sa.column("id", sa.Integer), sa.column("name", sa.String),
                     sa.column("description", sa.String), sa.column("system", sa.Boolean))
    op.bulk_insert(teams, [{"name": "Unassigned", "description": "People not yet in a team. They can use only the "
                            "tools open to everyone.", "system": True}])
    # Roles become teams with the same tools.
    op.execute("INSERT INTO teams (name, description, system) SELECT name, description, false FROM roles "
               "WHERE name <> 'Unassigned'")
    op.execute("INSERT INTO team_tools (team_id, tool_id) SELECT t.id, rs.skill_id FROM role_skills rs "
               "JOIN roles r ON r.id = rs.role_id JOIN teams t ON t.name = r.name")

    op.add_column("users", sa.Column("role", sa.String(20), nullable=False, server_default="member"))
    op.add_column("users", sa.Column("team_id", sa.Integer(), nullable=True))
    op.create_index("ix_users_team_id", "users", ["team_id"])
    op.execute("UPDATE users SET role = 'super_admin' WHERE is_admin")
    op.execute("UPDATE users SET team_id = (SELECT t.id FROM teams t JOIN roles r ON r.name = t.name "
               "WHERE r.id = users.role_id)")
    op.execute("UPDATE users SET team_id = (SELECT id FROM teams WHERE name = 'Unassigned') WHERE team_id IS NULL")

    with op.batch_alter_table("users") as batch:
        batch.alter_column("team_id", existing_type=sa.Integer(), nullable=False)
        batch.create_foreign_key("fk_users_team_id", "teams", ["team_id"], ["id"])
        batch.drop_column("role_id")
        batch.drop_column("is_admin")
    op.drop_table("role_skills")
    op.drop_table("roles")

    op.create_table(
        "break_glass_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(60), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(200), nullable=False),
        sa.Column("totp_secret_enc", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_totp_step", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    raise NotImplementedError("0004 is not reversible: restore from a backup taken before upgrading.")
