#!/usr/bin/env python3
"""One-time migration: drop three orphan tables from the live SQLite DBs.

Run from project root:
    uv run python scripts/migrate_drop_orphan_tables.py

Idempotent — uses ``DROP TABLE IF EXISTS`` so re-running is a no-op.

Drops:

- ``sessions.db.preferences``       — legacy from a removed preferences feature.
- ``raw_store.db.pipeline_runs``    — stale artefact from the ingestion code
                                       that moved to the ``knowledge-pipeline``
                                       repo.
- ``raw_store.db.processing_log``   — same origin as ``pipeline_runs``.

All three had 0 rows at the time of writing and no ``CREATE TABLE`` statement
anywhere in ``packages/`` or ``services/``. Verified safe to drop.

Run this LOCALLY and on production (Hetzner VM, over Tailscale) — the
schema diff between source and live DB is what ``poe schema-check`` guards,
so this script must run wherever the live DBs live.
"""

import shutil
import sqlite3
import sys

from datetime import datetime, timezone
from pathlib import Path

from core.config import settings

ORPHANS = [
    (settings.paths.sessions_db, "preferences"),
    (settings.paths.raw_store_db, "pipeline_runs"),
    (settings.paths.raw_store_db, "processing_log"),
]


def _backup(db_path: Path) -> Path:
    suffix = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = db_path.with_suffix(f".db.bak-{suffix}")
    shutil.copy2(db_path, backup)
    return backup


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
    )


def _row_count(conn: sqlite3.Connection, name: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]


def drop_orphans() -> None:
    backups: dict[Path, Path] = {}

    for db_path, table in ORPHANS:
        if not db_path.exists():
            print(f"[{db_path.name}] not found — nothing to migrate.")
            continue

        if db_path not in backups:
            backups[db_path] = _backup(db_path)
            print(f"[{db_path.name}] backup at {backups[db_path].name}")

        conn = sqlite3.connect(db_path)
        try:
            if not _table_exists(conn, table):
                print(f"[{db_path.name}] {table!r}: already absent — skipping.")
                continue

            rows = _row_count(conn, table)
            if rows > 0:
                print(
                    f"[{db_path.name}] {table!r}: REFUSING to drop — has {rows} rows. "
                    "Investigate before re-running."
                )
                sys.exit(2)

            conn.execute(f"DROP TABLE {table}")
            conn.commit()
            print(f"[{db_path.name}] {table!r}: dropped (was 0 rows).")
        finally:
            conn.close()


if __name__ == "__main__":
    drop_orphans()
