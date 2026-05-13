#!/usr/bin/env python3
"""One-time migration: add the `entities` table + `contents.entity_status` column.

Run from project root:
    uv run python scripts/migrate_entities_schema.py

Idempotent — each step checks whether it has already been applied.

The `entities` table is the substrate for Wave 3's `search_entities` agent tool.
The write path (extraction + normalization + upsert) lives in the companion
`knowledge-pipeline` repo; this script only puts the schema in place.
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
    has_entity_status = "entity_status" in contents_cols

    entities_exists = bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='entities'"
        ).fetchone()
    )

    if has_entity_status and entities_exists:
        print("Already migrated — nothing to do.")
        conn.close()
        return

    if not has_entity_status:
        print("Adding contents.entity_status column...")
        conn.execute(
            "ALTER TABLE contents "
            "ADD COLUMN entity_status TEXT NOT NULL DEFAULT 'pending'"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_contents_entity_status "
            "ON contents(entity_status) "
            "WHERE entity_status NOT IN ('indexed', 'skip')"
        )

    if not entities_exists:
        print("Creating entities table...")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS entities (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                name          TEXT NOT NULL,
                content_id    TEXT NOT NULL REFERENCES contents(content_id)
                              ON DELETE CASCADE,
                mentioned_at  TIMESTAMP NOT NULL DEFAULT
                              (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
                UNIQUE(name, content_id)
            );
            CREATE INDEX IF NOT EXISTS idx_entities_name
                ON entities(name);
            CREATE INDEX IF NOT EXISTS idx_entities_content
                ON entities(content_id);
            """
        )

    conn.commit()
    conn.close()
    print("Migration complete.")


if __name__ == "__main__":
    try:
        migrate()
    except Exception as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        sys.exit(1)
