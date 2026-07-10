#!/usr/bin/env python3
"""Phase 2 one-off: move user-model tables out of sessions.db into user_model.db.

MANUAL ONE-OFF — run once per environment (not part of any reconcile script):

    uv run python scripts/migrate_user_model.py

Copies `facts`, `facts_history`, `profile_attrs` from sessions.db into a fresh
user_model.db (created from knowledge/schema/user_model.sql), verifies the copy
with per-table checksums (count + sum of column lengths — catches silent
truncation a rowcount misses), runs foreign_key_check + integrity_check, stamps
`PRAGMA user_version = 2` on user_model.db, then renames the source tables to
`*_dormant` in sessions.db. The rename (not drop) keeps a rollback copy while
making any stale reader fail loudly instead of silently reading stale rows.
Dropping the `*_dormant` tables is a separate manual step days later.

A `.backup`-based snapshot of sessions.db is written next to it before any
change (sessions.db.pre-user-model-migration).
"""

import sqlite3
import sys

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TABLES = ["facts", "facts_history", "profile_attrs"]


def _checksum(conn: sqlite3.Connection, table: str) -> tuple:
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    sums = ", ".join(f"COALESCE(sum(length({c})),0)" for c in cols)
    return conn.execute(f"SELECT count(*), {sums} FROM {table}").fetchone()


def _ensure_user_model_db(user_model_db: Path) -> None:
    """Create user_model.db with its DDL — datasette lists it as a positional
    file and refuses to start when it's missing, so the file must exist even
    on environments with nothing to migrate."""
    from knowledge._db import load_schema

    with sqlite3.connect(user_model_db) as dest:
        dest.executescript(load_schema("user_model"))


def migrate(sessions_db: Path, user_model_db: Path) -> None:
    if not sessions_db.exists():
        sys.exit(f"sessions.db not found at {sessions_db}")
    with sqlite3.connect(sessions_db) as probe:
        names = {
            r[0]
            for r in probe.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    missing = [t for t in TABLES if t not in names]
    if missing:
        _ensure_user_model_db(user_model_db)
        print(
            f"source tables missing in {sessions_db}: {missing} — already "
            f"migrated or fresh environment. Ensured {user_model_db} exists; "
            "nothing to copy."
        )
        return

    backup = sessions_db.with_name(sessions_db.name + ".pre-user-model-migration")
    with sqlite3.connect(sessions_db) as src, sqlite3.connect(backup) as dst:
        src.backup(dst)

    _ensure_user_model_db(user_model_db)
    with sqlite3.connect(user_model_db) as dest:
        dest.execute("ATTACH DATABASE ? AS src", (str(sessions_db),))
        for table in TABLES:
            dest.execute(f"INSERT INTO {table} SELECT * FROM src.{table}")
        dest.commit()

        for table in TABLES:
            with sqlite3.connect(sessions_db) as src_conn:
                expected = _checksum(src_conn, table)
            got = _checksum(dest, table)
            if expected != got:
                sys.exit(
                    f"checksum mismatch on {table}: source {expected} vs "
                    f"copy {got} — aborting before touching the source. "
                    "user_model.db is safe to delete."
                )
        dest.execute("DETACH DATABASE src")

        fk = dest.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            sys.exit(f"foreign_key_check failed on {user_model_db}: {fk}")
        integrity = dest.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            sys.exit(f"integrity_check failed on {user_model_db}: {integrity}")
        dest.execute("PRAGMA user_version = 2")

    with sqlite3.connect(sessions_db) as src_conn:
        for table in TABLES:
            src_conn.execute(f"ALTER TABLE {table} RENAME TO {table}_dormant")

    print(
        f"Moved {TABLES} into {user_model_db} (user_version=2). "
        f"Source tables renamed *_dormant in {sessions_db}; backup at {backup}. "
        "Drop the *_dormant tables manually once the new DB has soaked."
    )


if __name__ == "__main__":
    from core.config import settings

    migrate(settings.paths.sessions_db, settings.paths.user_model_db)
