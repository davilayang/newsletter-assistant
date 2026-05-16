#!/usr/bin/env python3
"""One-time migration: add and backfill the `contents.last_accessed_at` column.

Run from project root:
    uv run python scripts/migrate_last_accessed_at.py

Idempotent — upgrades both "no column yet" and the earlier nullable-column shape
to the final required/backfilled schema.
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

    contents_cols = {
        row[1]: {"notnull": bool(row[3])}
        for row in conn.execute("PRAGMA table_info(contents)")
    }
    has_last_accessed_at = "last_accessed_at" in contents_cols
    is_required = contents_cols.get("last_accessed_at", {}).get("notnull", False)
    if has_last_accessed_at and is_required:
        print("last_accessed_at column already present and required — nothing to do.")
        conn.close()
        return

    conn.execute("PRAGMA foreign_keys=OFF;")
    if not has_last_accessed_at:
        conn.execute("ALTER TABLE contents ADD COLUMN last_accessed_at TIMESTAMP;")

    conn.execute(
        "UPDATE contents SET last_accessed_at = stored_at WHERE last_accessed_at IS NULL"
    )

    conn.executescript(
        """
        CREATE TABLE contents_new (
            content_id       TEXT PRIMARY KEY,
            newsletter_id    INTEGER REFERENCES newsletters(id),
            source_key       TEXT NOT NULL,
            content_origin   TEXT NOT NULL DEFAULT 'newsletter',
            content_date     DATE,
            title            TEXT NOT NULL DEFAULT '',
            author           TEXT NOT NULL DEFAULT '',
            url              TEXT,
            content_md       TEXT NOT NULL DEFAULT '',
            scrape_status    TEXT NOT NULL DEFAULT 'full',
            fetch_tier       TEXT,
            fetch_attempts   INTEGER NOT NULL DEFAULT 0,
            vector_status    TEXT NOT NULL DEFAULT 'pending',
            entity_status    TEXT NOT NULL DEFAULT 'pending',
            last_accessed_at TIMESTAMP NOT NULL,
            stored_at        TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        );

        INSERT INTO contents_new (
            content_id, newsletter_id, source_key, content_origin,
            content_date, title, author, url, content_md, scrape_status,
            fetch_tier, fetch_attempts, vector_status, entity_status,
            last_accessed_at, stored_at
        )
        SELECT
            content_id, newsletter_id, source_key, content_origin,
            content_date, title, author, url, content_md, scrape_status,
            fetch_tier, fetch_attempts, vector_status, entity_status,
            last_accessed_at, stored_at
        FROM contents;

        DROP TABLE contents;
        ALTER TABLE contents_new RENAME TO contents;

        CREATE INDEX idx_contents_newsletter_id
            ON contents(newsletter_id);
        CREATE INDEX idx_contents_source_date
            ON contents(source_key, content_date);
        CREATE INDEX idx_contents_vector_status
            ON contents(vector_status) WHERE vector_status NOT IN ('indexed', 'skip');
        CREATE INDEX idx_contents_origin
            ON contents(content_origin);
        """
    )
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.commit()
    conn.close()
    print("Added/backfilled last_accessed_at and enforced NOT NULL.")


if __name__ == "__main__":
    try:
        migrate()
    except Exception as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        sys.exit(1)
