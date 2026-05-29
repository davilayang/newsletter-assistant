# tests/eval/test_replay_tool_rows.py
#
# Pins SessionReplay.turns_with_tool_results() against both
# post-_MIGRATE_TURNS_V2 sessions (tool_call + tool rows with shared
# tool_call_id) and legacy sessions (only tool_call rows; tool_call_id
# stays NULL so the consumer can fall back to raw_store reconstruction).

import sqlite3

from pathlib import Path

import pytest

from eval.replay.session import SessionReplay
from knowledge.session_store import (
    _session_tables_initialised,
    append_turn,
    create_session,
)


@pytest.fixture()
def replay_dbs(tmp_path: Path) -> tuple[Path, Path]:
    sessions_db = tmp_path / "sessions.db"
    raw_store_db = tmp_path / "raw_store.db"
    _session_tables_initialised.discard(sessions_db)
    return sessions_db, raw_store_db


def test_turns_with_tool_results_pairs_by_tool_call_id(
    replay_dbs: tuple[Path, Path],
) -> None:
    sessions_db, raw_store_db = replay_dbs
    create_session("s1", db_path=sessions_db)
    append_turn("s1", "user", "fetch the medium article", db_path=sessions_db)
    append_turn(
        "s1",
        "tool_call",
        "fetch_user_content(url=...)",
        db_path=sessions_db,
        tool_call_id="call_abc",
    )
    append_turn(
        "s1",
        "tool",
        "extracted markdown body",
        db_path=sessions_db,
        tool_call_id="call_abc",
    )
    append_turn("s1", "assistant", "here is the summary", db_path=sessions_db)

    rows = SessionReplay(
        "s1",
        sessions_db_path=sessions_db,
        raw_store_db_path=raw_store_db,
    ).turns_with_tool_results()

    assert [r["role"] for r in rows] == ["user", "tool_call", "tool", "assistant"]
    by_call_id = {r["tool_call_id"]: r for r in rows if r["role"] == "tool"}
    assert by_call_id["call_abc"]["content"] == "extracted markdown body"
    tool_call_row = next(r for r in rows if r["role"] == "tool_call")
    assert tool_call_row["tool_call_id"] == "call_abc"
    assert rows[0]["tool_call_id"] is None
    assert rows[-1]["tool_call_id"] is None


def test_turns_with_tool_results_legacy_session_keeps_tool_call_id_null(
    tmp_path: Path,
) -> None:
    # Build a sessions DB with the OLD schema (no tool_call_id).
    sessions_db = tmp_path / "legacy_sessions.db"
    with sqlite3.connect(sessions_db) as con:
        con.execute(
            "CREATE TABLE sessions ("
            "  session_id TEXT PRIMARY KEY,"
            "  started_at TIMESTAMP NOT NULL,"
            "  ended_at   TIMESTAMP,"
            "  summary    TEXT"
            ")"
        )
        con.execute(
            "CREATE TABLE turns ("
            "  id         INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  session_id TEXT NOT NULL REFERENCES sessions(session_id),"
            "  role       TEXT NOT NULL,"
            "  content    TEXT NOT NULL,"
            "  timestamp  TIMESTAMP NOT NULL"
            ")"
        )
        con.execute(
            "INSERT INTO sessions (session_id, started_at) VALUES (?, ?)",
            ("legacy", "2026-01-01T00:00:00+00:00"),
        )
        con.execute(
            "INSERT INTO turns (session_id, role, content, timestamp) "
            "VALUES (?, ?, ?, ?)",
            ("legacy", "tool_call", "fetch(...)", "2026-01-01T00:00:01+00:00"),
        )

    # Mirror production: agent boot triggers _connect → migration adds the
    # column, but existing rows remain NULL.
    _session_tables_initialised.discard(sessions_db)
    from knowledge.session_store import _connect

    with _connect(sessions_db):
        pass

    rows = SessionReplay(
        "legacy",
        sessions_db_path=sessions_db,
        raw_store_db_path=tmp_path / "raw_store.db",
    ).turns_with_tool_results()

    assert len(rows) == 1
    assert rows[0]["role"] == "tool_call"
    assert rows[0]["tool_call_id"] is None
