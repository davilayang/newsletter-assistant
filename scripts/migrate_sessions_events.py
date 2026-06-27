#!/usr/bin/env python3
"""Backfill the ordered `events` log + enriched `tool_calls` from legacy `turns`.

Phase-0 of the sessions/events/tool_calls refactor: `turns` overloaded
conversation with tool machinery and duplicated `tool_calls`. This migration is
ADDITIVE and reversible — it creates `events`, adds `tool_calls.provider_call_id
/ content_id / quality_flag / triggering_event_id`, and backfills both from the
existing `turns`/`tool_calls` rows. It drops nothing; the dual-write window and
reader cutover happen later.

Run from project root:
    uv run python scripts/migrate_sessions_events.py [path/to/sessions.db]

Safe to re-run — sessions that already have `events` rows are skipped.

Backfill invariants (the replay contract):
  1. `events.seq` reproduces `turns.id ASC` (the order every reader already
     uses) — NOT timestamp, which has same-second ties in live data.
  2. The provider call id survives as `tool_calls.provider_call_id`
     (legacy rows that never had one stay NULL).
  3. A tool call's `tool_call`/`tool_result` events both reference its
     `tool_calls` row; grouping/order follow from seq.
"""

import shutil
import sqlite3
import sys

from datetime import datetime, timezone
from pathlib import Path

from core.config import settings
from knowledge.session_store import (
    _CREATE_EVENTS,
    _MIGRATE_TOOL_CALLS_V2,
    classify_quality,
    extract_content_id,
)

DB_PATH: Path = settings.paths.sessions_db

_ROLE_TO_TYPE = {
    "user": "user_msg",
    "assistant": "assistant_msg",
    "tool_call": "tool_call",
    "tool": "tool_result",
}


def _apply_ddl(conn: sqlite3.Connection) -> None:
    """Create `events` + add the new `tool_calls` columns. Idempotent."""
    conn.executescript(_CREATE_EVENTS)
    for stmt in _MIGRATE_TOOL_CALLS_V2:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            pass  # column/index already exists


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(
        r["name"] == column
        for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
    )


def _backfill_session(
    conn: sqlite3.Connection, session_id: str, *, has_tool_call_id: bool
) -> None:
    """Backfill `events` + enrich `tool_calls` for one session, in turn-id order."""
    tcid_col = "tool_call_id" if has_tool_call_id else "NULL AS tool_call_id"
    turns = conn.execute(
        f"SELECT id, role, content, timestamp, {tcid_col} FROM turns "
        "WHERE session_id = ? ORDER BY id",
        (session_id,),
    ).fetchall()
    tool_calls = conn.execute(
        "SELECT id, arguments, result, is_error FROM tool_calls "
        "WHERE session_id = ? ORDER BY id",
        (session_id,),
    ).fetchall()

    tc_idx = 0
    last_tc_id: int | None = None
    # provider call id → tool_calls.id, so a tool_result links to its own call
    # even when results arrive out of order (not just the last-seen call).
    by_provider: dict[str, int] = {}
    for seq, turn in enumerate(turns, start=1):
        ev_type = _ROLE_TO_TYPE.get(turn["role"], turn["role"])
        content: str | None = None
        tool_call_ref: int | None = None

        if turn["role"] == "tool_call":
            tc = tool_calls[tc_idx] if tc_idx < len(tool_calls) else None
            tc_idx += 1
            if tc is not None:
                tool_call_ref = tc["id"]
                last_tc_id = tc["id"]
                if turn["tool_call_id"]:
                    by_provider[turn["tool_call_id"]] = tc["id"]
        elif turn["role"] == "tool":
            tool_call_ref = by_provider.get(turn["tool_call_id"], last_tc_id)
        else:
            content = turn["content"]

        event_id = conn.execute(
            "INSERT INTO events (session_id, seq, timestamp, type, content, tool_call_ref) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, seq, turn["timestamp"], ev_type, content, tool_call_ref),
        ).lastrowid

        # Enrich the tool_calls row from its issuing tool_call turn.
        if turn["role"] == "tool_call" and tool_call_ref is not None:
            tc = tool_calls[tc_idx - 1]
            conn.execute(
                "UPDATE tool_calls SET provider_call_id = ?, content_id = ?, "
                "quality_flag = ?, triggering_event_id = ? WHERE id = ?",
                (
                    turn["tool_call_id"],
                    extract_content_id(tc["arguments"], tc["result"]),
                    classify_quality(tc["result"], is_error=bool(tc["is_error"])),
                    event_id,
                    tool_call_ref,
                ),
            )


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
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    # Read column presence BEFORE _apply_ddl could touch turns. A truly
    # pre-_MIGRATE_TURNS_V2 db has no turns.tool_call_id — backfill must
    # leave provider_call_id NULL there, not abort.
    has_tool_call_id = _has_column(conn, "turns", "tool_call_id")
    _apply_ddl(conn)

    sessions = [
        r["session_id"]
        for r in conn.execute("SELECT session_id FROM sessions").fetchall()
    ]
    migrated = skipped = 0
    for session_id in sessions:
        # Coarse but safe: the whole backfill commits once at the end, so a
        # session either has all its events or none — a crashed prior run
        # rolls back and re-runs clean. Any existing event => already done.
        already = conn.execute(
            "SELECT 1 FROM events WHERE session_id = ? LIMIT 1", (session_id,)
        ).fetchone()
        if already:
            skipped += 1
            continue
        _backfill_session(conn, session_id, has_tool_call_id=has_tool_call_id)
        migrated += 1

    conn.commit()
    result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    total_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    conn.close()
    print(
        f"Backfilled {migrated} session(s), skipped {skipped} already-migrated; "
        f"{total_events} events total. Integrity check: {result}"
    )


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DB_PATH
    migrate(path)
