"""Standalone run worker. Run as many as needed, on as many hosts as needed:

    cd api && .venv/bin/python -m platform_api.worker_main

Each process runs WORKER_SLOTS turns at once. SIGTERM (a deploy or scale-down) stops it taking new turns and lets
running ones finish for up to WORKER_GRACE_S seconds; anything still running after that is failed by another
worker's reaper once its heartbeat goes stale.
"""
from __future__ import annotations

import logging
import os
import signal
import threading

from platform_api import knowledge as kb
from platform_api.config import get_settings
from platform_api.db import SessionLocal, init_db
from platform_api.observability import configure_logging
from platform_api.repos import load_repos
from platform_api.security import Vault
from platform_api.services import tool_import
from platform_api.services.tool_registry import ToolRegistry
from platform_api.worker import WorkerPool

log = logging.getLogger("platform.worker")


def main() -> None:
    s = get_settings()
    s.validate()
    configure_logging(s.log_level, s.log_format)
    s.data_dir.mkdir(parents=True, exist_ok=True)
    # Each slot uses at most two connections at once (its run and its heartbeat), plus the dispatcher and reaper.
    init_db(s.database_url, migrate=s.migrate_on_start, pool_size=2 * s.worker_slots + 4, max_overflow=4)
    with SessionLocal() as db:
        kb.ensure_index(db)
    with SessionLocal() as db:
        tool_import.import_if_empty(db, s)
    pool = WorkerPool(s, ToolRegistry(s), load_repos(s), Vault.from_settings(s), slots=s.worker_slots)
    stop = threading.Event()

    def on_signal(signum: int, _frame: object) -> None:
        log.info("received %s, draining", signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    pool.start()
    stop.wait()
    pool.stop(grace_s=float(os.environ.get("WORKER_GRACE_S", "120")))


if __name__ == "__main__":
    main()
