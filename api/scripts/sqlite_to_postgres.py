"""Copy the pilot's SQLite database into an empty Postgres database.

    cd api && .venv/bin/python scripts/sqlite_to_postgres.py \
        --sqlite ~/skills-platform-data/platform.db \
        --postgres postgresql+psycopg://unitool:unitool@localhost:5432/unitool

The target is migrated to the latest schema first and must be empty. Every table is copied in dependency order,
id sequences are moved past the copied ids, the knowledge-base search index is rebuilt, and row counts are compared.
The SQLite file is only read.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_api import db as dbmod  # noqa: E402
from platform_api import knowledge  # noqa: E402

BATCH = 1000


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sqlite", required=True, type=Path)
    ap.add_argument("--postgres", required=True)
    args = ap.parse_args()
    src_path = args.sqlite.expanduser()
    if not src_path.is_file():
        print(f"No SQLite file at {src_path}", file=sys.stderr)
        return 2

    src = create_engine(f"sqlite:///{src_path}?mode=ro", connect_args={"uri": True})
    dbmod.init_db(args.postgres, migrate=True)           # target schema at head
    dst = create_engine(args.postgres)

    tables = [t for t in dbmod.Base.metadata.sorted_tables if t.name in inspect(src).get_table_names()]
    with dst.connect() as conn:
        busy = [t.name for t in tables if conn.execute(select(func.count()).select_from(t)).scalar()]
    if busy:
        print(f"Target is not empty ({', '.join(busy)}). Nothing copied.", file=sys.stderr)
        return 1

    counts: dict[str, int] = {}
    with src.connect() as s_conn, dst.begin() as d_conn:
        for table in tables:
            rows = [dict(r._mapping) for r in s_conn.execute(select(table))]
            for i in range(0, len(rows), BATCH):
                d_conn.execute(table.insert(), rows[i:i + BATCH])
            counts[table.name] = len(rows)
            pk = list(table.primary_key.columns)
            if len(pk) == 1 and pk[0].autoincrement is not False and pk[0].type.python_type is int and rows:
                # Table and column names come from our own models, not from input.
                seq = f"SELECT setval(pg_get_serial_sequence('{table.name}', '{pk[0].name}'), (SELECT max({pk[0].name}) FROM {table.name}))"  # noqa: S608, E501
                d_conn.execute(text(seq))
            print(f"  {table.name:24} {len(rows):>7} rows")

    with dbmod.SessionLocal() as session:
        indexed = knowledge.reindex_all(session)
    print(f"  search index             {indexed:>7} notes")

    with dst.connect() as conn:
        wrong = {t.name: (counts[t.name], conn.execute(select(func.count()).select_from(t)).scalar())
                 for t in tables if conn.execute(select(func.count()).select_from(t)).scalar() != counts[t.name]}
    if wrong:
        print(f"Row counts differ: {wrong}", file=sys.stderr)
        return 1
    print("Done. Row counts match.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
