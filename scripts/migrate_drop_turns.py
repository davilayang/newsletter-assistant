#!/usr/bin/env python3
"""Phase 3 one-off: finish the turns→events cutover on an existing sessions.db.

MANUAL ONE-OFF — run once per environment (not part of any reconcile script):

    uv run python scripts/migrate_drop_turns.py [path/to/sessions.db]

Backfills `events` from legacy `turns` via scripts/migrate_sessions_events.py
(idempotent — sessions that already have events rows from the dual-write
window are skipped, and that script takes its own `.backup` snapshot first),
then renames `turns` to `turns_dormant` and stamps `PRAGMA user_version = 3`.
The rename (not drop) keeps a rollback copy while making any stale reader
fail loudly instead of silently reading stale rows. Dropping `turns_dormant`
is a separate manual step days later, after the events readers have soaked.

Fresh post-cutover DBs (no `turns` table) just get the version stamp.
"""

import sqlite3
import sys

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.migrate_sessions_events import migrate as backfill_events  # noqa: E402


def migrate(sessions_db: Path) -> None:
    if not sessions_db.exists():
        sys.exit(f"sessions.db not found at {sessions_db}")

    with sqlite3.connect(sessions_db) as conn:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    if version >= 3:
        print(f"{sessions_db} already at user_version {version} — nothing to do.")
        return

    if "turns" in tables:
        backfill_events(sessions_db)
        with sqlite3.connect(sessions_db) as conn:
            conn.execute("ALTER TABLE turns RENAME TO turns_dormant")
        print(
            f"Renamed turns -> turns_dormant in {sessions_db}. "
            "Drop it manually once the events readers have soaked."
        )
    else:
        print(f"No turns table in {sessions_db} — fresh post-cutover DB.")

    with sqlite3.connect(sessions_db) as conn:
        conn.execute("PRAGMA user_version = 3")
    print(f"Stamped user_version = 3 on {sessions_db}.")


if __name__ == "__main__":
    from core.config import settings

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else settings.paths.sessions_db
    migrate(path)
