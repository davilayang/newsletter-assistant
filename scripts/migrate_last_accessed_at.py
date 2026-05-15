#!/usr/bin/env python3
"""One-time migration: add the `contents.last_accessed_at` column.

Run from project root:
    uv run python scripts/migrate_last_accessed_at.py

Idempotent — checks whether the column already exists before altering.
"""

import shutil
import sqlite3
import sys

from datetime import datetime, timezone
from pathlib import Path

from core.config import settings

DB_PATH: Path = settings.paths.raw_store_db


def migrate(db_path: Path = DB_PATH) -> None:
    if not db_path.exists():
        print(f"Database not found at {db_path} — nothing to migrate.")
        return

    backup = db_path.with_suffix(
        f".db.bak-{datetime.now(tz=timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    )
    shutil.copy2(db_path, backup)
    print(f"Backup: {backup}")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")

    contents_cols = {row[1] for row in conn.execute("PRAGMA table_info(contents)")}
    if "last_accessed_at" in contents_cols:
        print("last_accessed_at column already present — nothing to do.")
        conn.close()
        return

    conn.execute("ALTER TABLE contents ADD COLUMN last_accessed_at TIMESTAMP;")
    conn.commit()
    conn.close()
    print("Added last_accessed_at column.")


if __name__ == "__main__":
    try:
        migrate()
    except Exception as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        sys.exit(1)
