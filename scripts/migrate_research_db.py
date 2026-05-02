#!/usr/bin/env python3
"""Migrate research.db schema.

Runs all pending migrations in order. Each migration checks if it has
already been applied before running. Safe to run repeatedly.

Usage:
    uv run python scripts/migrate_research_db.py
"""

import sqlite3
import sys

from pathlib import Path

from core.config import settings

DB_PATH: Path = settings.paths.research_db


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys=OFF;")
    return conn


def _get_schema(conn: sqlite3.Connection, table: str) -> str | None:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row[0] if row else None


# ── Migrations ──────────────────────────────────────────────────────────────


def migrate_001_drop_claude_role(conn: sqlite3.Connection) -> bool:
    """Replace 'claude' role with 'assistant' in messages table."""
    schema = _get_schema(conn, "messages")
    if not schema or "'claude'" not in schema:
        return False

    count = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE role = 'claude'"
    ).fetchone()[0]
    print(f"  001: Converting {count} 'claude' rows → 'assistant'...")

    conn.executescript("""
        BEGIN;

        CREATE TABLE messages_new (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            research_session_id  TEXT NOT NULL REFERENCES sessions(research_session_id) ON DELETE CASCADE,
            role                 TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'error')),
            content              TEXT NOT NULL,
            document_id          INTEGER REFERENCES documents(id),
            created_at           TIMESTAMP NOT NULL
        );

        -- Copy with role conversion: 'claude' → 'assistant'
        INSERT INTO messages_new
            SELECT id, research_session_id,
                   CASE WHEN role = 'claude' THEN 'assistant' ELSE role END,
                   content, document_id, created_at
            FROM messages;

        DROP TABLE messages;
        ALTER TABLE messages_new RENAME TO messages;
        CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(research_session_id);

        COMMIT;
    """)
    return True


def migrate_002_add_provider_column(conn: sqlite3.Connection) -> bool:
    """Add provider column to sessions table."""
    schema = _get_schema(conn, "sessions")
    if not schema or "provider" in schema:
        return False

    print("  002: Adding provider column to sessions...")
    conn.execute(
        "ALTER TABLE sessions ADD COLUMN provider TEXT NOT NULL DEFAULT 'gemini'"
    )
    conn.commit()
    return True


# Add future migrations here as migrate_003_xxx, etc.

MIGRATIONS = [
    migrate_001_drop_claude_role,
    migrate_002_add_provider_column,
]


# ── Runner ──────────────────────────────────────────────────────────────────


def migrate() -> None:
    if not DB_PATH.exists():
        print(f"{DB_PATH} does not exist — nothing to migrate.")
        return

    conn = _get_conn()
    applied = 0
    for fn in MIGRATIONS:
        try:
            if fn(conn):
                applied += 1
                print(f"  {fn.__name__}: applied")
        except Exception as e:
            print(f"  {fn.__name__}: FAILED — {e}", file=sys.stderr)
            conn.close()
            sys.exit(1)

    conn.execute("PRAGMA foreign_keys=ON;")
    conn.close()

    if applied:
        print(f"Done. {applied} migration(s) applied.")
    else:
        print("All migrations already applied.")


if __name__ == "__main__":
    migrate()
