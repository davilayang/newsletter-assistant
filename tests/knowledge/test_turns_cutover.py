# tests/knowledge/test_turns_cutover.py
#
# Pins the Phase-3 turns→events cutover: `get_session_turns` reconstructs the
# legacy TurnRow shape from `events` (+ `tool_calls`), the dual-write is gone,
# and fresh DBs carry no `turns` table at all.

import sqlite3

from pathlib import Path

import pytest

from knowledge.session_store import (
    _session_tables_initialised,
    create_session,
    get_session_turns,
    record_message,
    record_tool_call,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "test_sessions.db"
    _session_tables_initialised.discard(path)
    return path


def test_get_session_turns_reads_messages_from_events(db: Path) -> None:
    create_session("s1", db_path=db)
    record_message("s1", "user", "hello", db_path=db)
    record_message("s1", "assistant", "hi there", db_path=db)
    turns = get_session_turns("s1", db_path=db)

    assert [(t.role, t.content) for t in turns] == [
        ("user", "hello"),
        ("assistant", "hi there"),
    ]


def test_get_session_turns_reconstructs_tool_rows_from_events(db: Path) -> None:
    create_session("s1", db_path=db)
    record_tool_call(
        "s1",
        tool_name="fetch_subscription_item",
        arguments='{"source_key": "tldr", "url": "https://x"}',
        result="[content_id: tldr::https://x]\nArticle body",
        provider_call_id="call_abc",
        db_path=db,
    )
    turns = get_session_turns("s1", db_path=db)

    assert [(t.role, t.content, t.tool_call_id) for t in turns] == [
        (
            "tool_call",
            'fetch_subscription_item({"source_key": "tldr", "url": "https://x"})',
            "call_abc",
        ),
        ("tool", "[content_id: tldr::https://x]\nArticle body", "call_abc"),
    ]


def test_get_session_turns_prefixes_tool_error_result(db: Path) -> None:
    create_session("s1", db_path=db)
    record_tool_call(
        "s1",
        tool_name="fetch_user_content",
        arguments="{}",
        result="boom",
        is_error=True,
        db_path=db,
    )
    tool_rows = [t for t in get_session_turns("s1", db_path=db) if t.role == "tool"]

    assert tool_rows[0].content == "[TOOL ERROR]\nboom"


def test_fresh_db_has_no_turns_table_and_writers_work(db: Path) -> None:
    create_session("s1", db_path=db)
    record_message("s1", "user", "hello", db_path=db)
    record_tool_call("s1", tool_name="recall", arguments="{}", result="ok", db_path=db)

    with sqlite3.connect(db) as con:
        tables = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert "turns" not in tables
    assert [t.role for t in get_session_turns("s1", db_path=db)] == [
        "user",
        "tool_call",
        "tool",
    ]
