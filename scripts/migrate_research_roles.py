#!/usr/bin/env python3
"""Migrate research.db messages table to allow 'assistant' role.

The original CHECK constraint only allowed ('user', 'claude', 'error').
SQLite doesn't support ALTER COLUMN, so we recreate the table.

Usage:
    uv run python scripts/migrate_research_roles.py
"""

import sqlite3
import sys

from pathlib import Path

DB_PATH = Path("data/research.db")


def migrate() -> None:
    if not DB_PATH.exists():
        print(f"{DB_PATH} does not exist — nothing to migrate.")
        return

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys=OFF;")

    # Check if migration is needed
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='messages'"
    ).fetchone()
    if row and "'assistant'" in row[0]:
        print("Already migrated — 'assistant' role present in CHECK constraint.")
        conn.close()
        return

    print("Migrating messages table to add 'assistant' role...")
    conn.executescript("""
        BEGIN;

        CREATE TABLE messages_new (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            research_session_id  TEXT NOT NULL REFERENCES sessions(research_session_id) ON DELETE CASCADE,
            role                 TEXT NOT NULL CHECK (role IN ('user', 'claude', 'assistant', 'error')),
            content              TEXT NOT NULL,
            document_id          INTEGER REFERENCES documents(id),
            created_at           TIMESTAMP NOT NULL
        );

        INSERT INTO messages_new SELECT * FROM messages;

        DROP TABLE messages;
        ALTER TABLE messages_new RENAME TO messages;

        CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(research_session_id);

        COMMIT;
    """)
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.close()
    print("Done.")


if __name__ == "__main__":
    try:
        migrate()
    except Exception as e:
        print(f"Migration failed: {e}", file=sys.stderr)
        sys.exit(1)
