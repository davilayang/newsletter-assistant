#!/usr/bin/env python3
"""One-time migration: make newsletter_id nullable and add content_origin column.

Run from project root:
    uv run python scripts/migrate_content_origin.py

Safe to re-run — each step checks whether it's already been applied.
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

    # Back up before touching anything
    backup = db_path.with_suffix(
        f".db.bak-{datetime.now(tz=timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    )
    shutil.copy2(db_path, backup)
    print(f"Backup: {backup}")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=OFF;")  # required for table rebuild

    cur = conn.execute("PRAGMA table_info(contents)")
    columns = {row[1] for row in cur.fetchall()}

    needs_rebuild = False
    needs_add_column = False

    # Check if newsletter_id is NOT NULL (needs rebuild to make nullable)
    cur = conn.execute("PRAGMA table_info(contents)")
    for row in cur.fetchall():
        # row: (cid, name, type, notnull, dflt_value, pk)
        if row[1] == "newsletter_id" and row[3] == 1:  # notnull=1
            needs_rebuild = True
            break

    if "content_origin" not in columns:
        needs_add_column = True

    if not needs_rebuild and not needs_add_column:
        print("Already migrated — nothing to do.")
        conn.close()
        return

    if needs_rebuild:
        print("Rebuilding contents table (newsletter_id NOT NULL → nullable)...")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS contents_new (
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
                stored_at        TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
            );

            INSERT INTO contents_new
                (content_id, newsletter_id, source_key, content_origin,
                 content_date, title, author, url, content_md,
                 scrape_status, fetch_tier, fetch_attempts, vector_status, stored_at)
            SELECT
                content_id, newsletter_id, source_key,
                CASE WHEN source_key = 'web' THEN 'user' ELSE 'newsletter' END,
                content_date, title, author, url, content_md,
                scrape_status, fetch_tier, fetch_attempts, vector_status, stored_at
            FROM contents;

            DROP TABLE contents;
            ALTER TABLE contents_new RENAME TO contents;

            CREATE INDEX IF NOT EXISTS idx_contents_newsletter_id
                ON contents(newsletter_id);
            CREATE INDEX IF NOT EXISTS idx_contents_source_date
                ON contents(source_key, content_date);
            CREATE INDEX IF NOT EXISTS idx_contents_vector_status
                ON contents(vector_status) WHERE vector_status NOT IN ('indexed', 'skip');
            CREATE INDEX IF NOT EXISTS idx_contents_origin
                ON contents(content_origin);
            """
        )
        print("  Done.")
    elif needs_add_column:
        # newsletter_id is already nullable, just add the column
        print("Adding content_origin column...")
        conn.execute(
            "ALTER TABLE contents ADD COLUMN content_origin TEXT NOT NULL DEFAULT 'newsletter'"
        )
        conn.execute(
            "UPDATE contents SET content_origin = 'user' WHERE source_key = 'web'"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_contents_origin ON contents(content_origin)"
        )
        print("  Done.")

    conn.execute("PRAGMA foreign_keys=ON;")
    conn.commit()
    conn.close()

    # Integrity check
    conn = sqlite3.connect(db_path)
    result = conn.execute("PRAGMA integrity_check").fetchone()
    conn.close()
    print(f"Integrity check: {result[0]}")


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DB_PATH
    migrate(path)
