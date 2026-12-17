"""Alembic environment. Uses the same models and database URL as the app."""
from __future__ import annotations

import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from platform_api.db import Base

config = context.config
target_metadata = Base.metadata
# Search indexes are managed outside the models: FTS5 on SQLite (created at start-up), kb_search on Postgres.
IGNORED_TABLES = ("kb_fts", "kb_search")


def include_object(obj, name, type_, reflected, compare_to):
    return not (type_ == "table" and name and name.startswith(IGNORED_TABLES))


def database_url() -> str:
    url = config.attributes.get("url") or context.get_x_argument(as_dictionary=True).get("url") \
        or os.environ.get("DATABASE_URL")
    if not url:
        from platform_api.config import get_settings
        url = get_settings().database_url
    return url


def run_offline() -> None:
    url = database_url()
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, compare_type=True,
                      include_object=include_object,
                      render_as_batch=url.startswith("sqlite"))
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:                       # called from the app with an open connection
        _run(connection)
        return
    engine = engine_from_config({"sqlalchemy.url": database_url()}, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with engine.connect() as conn:
        _run(conn)


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True,
                      include_object=include_object,
                      render_as_batch=connection.dialect.name == "sqlite")
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
