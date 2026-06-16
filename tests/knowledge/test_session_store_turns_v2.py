# tests/knowledge/test_session_store_turns_v2.py
#
# Pins the _MIGRATE_TURNS_V2 schema + the tool_call_id kwarg on append_turn.

import sqlite3

from pathlib import Path

import pytest

from knowledge.session_store import (
    _session_tables_initialised,
    append_turn,
    create_session,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "test_sessions.db"
    _session_tables_initialised.discard(path)
    return path


def _table_columns(db_path: Path, table: str) -> list[str]:
    with sqlite3.connect(db_path) as con:
        rows = con.execute(f"PRAGMA table_info({table})").fetchall()
    return [r[1] for r in rows]


def test_create_turns_includes_tool_call_id_on_fresh_db(db: Path) -> None:
    create_session("s1", db_path=db)
    assert "tool_call_id" in _table_columns(db, "turns")


def test_migrate_turns_v2_adds_tool_call_id_to_existing_db(tmp_path: Path) -> None:
    db = tmp_path / "legacy_sessions.db"
    with sqlite3.connect(db) as con:
        con.execute(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY,
                started_at TIMESTAMP NOT NULL,
                ended_at   TIMESTAMP,
                summary    TEXT
            )
            """
        )
        con.execute(
            """
            CREATE TABLE turns (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL REFERENCES sessions(session_id),
                role       TEXT NOT NULL,
                content    TEXT NOT NULL,
                timestamp  TIMESTAMP NOT NULL
            )
            """
        )
    assert "tool_call_id" not in _table_columns(db, "turns")

    _session_tables_initialised.discard(db)
    create_session("s1", db_path=db)

    assert "tool_call_id" in _table_columns(db, "turns")


def test_append_turn_persists_tool_call_id(db: Path) -> None:
    create_session("s1", db_path=db)
    append_turn("s1", "tool", "result body", db_path=db, tool_call_id="call_abc")
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT role, content, tool_call_id FROM turns WHERE session_id = ?",
            ("s1",),
        ).fetchone()
    assert row["role"] == "tool"
    assert row["content"] == "result body"
    assert row["tool_call_id"] == "call_abc"


def test_append_turn_defaults_to_null_tool_call_id(db: Path) -> None:
    create_session("s1", db_path=db)
    append_turn("s1", "user", "hello", db_path=db)
    with sqlite3.connect(db) as con:
        row = con.execute(
            "SELECT tool_call_id FROM turns WHERE session_id = ?", ("s1",)
        ).fetchone()
    assert row[0] is None


def test_append_turn_returns_inserted_row_id(db: Path) -> None:
    create_session("s1", db_path=db)
    rid1 = append_turn("s1", "user", "one", db_path=db)
    rid2 = append_turn("s1", "user", "two", db_path=db)
    assert isinstance(rid1, int)
    assert isinstance(rid2, int)
    assert rid2 == rid1 + 1


def test_append_turn_raises_integrity_error_when_session_missing(db: Path) -> None:
    # FK guard on turns(session_id) — `agent.on_conversation_item` catches
    # this to handle the race where the frontend's "delete session" UI
    # button removes the sessions row before LiveKit drains its event
    # queue. Production trace 2026-06-15 22:44:09 (session
    # `newsletter-df0dd42f5dec`): delete fired at 22:43:50, late
    # conversation_item_added at 22:44:09 → FOREIGN KEY constraint failed.
    # If this assertion ever stops holding, the FK guard goes silent and
    # the catch in agent.py is dead code.
    _session_tables_initialised.discard(db)
    with pytest.raises(sqlite3.IntegrityError):
        append_turn("s-never-created", "user", "ghost", db_path=db)
