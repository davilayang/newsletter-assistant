# tests/knowledge/test_migrate_sessions_events.py
#
# Pins the standalone backfill that lifts a legacy `turns`/`tool_calls`
# sessions.db into the new ordered `events` log + enriched `tool_calls`.

import importlib
import sqlite3

from pathlib import Path

import pytest

migrate_mod = importlib.import_module("scripts.migrate_sessions_events")


def _legacy_db(path: Path) -> None:
    """A pre-refactor sessions.db with one conversation + two tool calls
    (the second is result-less, exercising the multi-call / no-result path)."""
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE sessions (session_id TEXT PRIMARY KEY, started_at TIMESTAMP NOT NULL,
            ended_at TIMESTAMP, summary TEXT);
        CREATE TABLE turns (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, timestamp TIMESTAMP NOT NULL,
            tool_call_id TEXT);
        CREATE TABLE tool_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            tool_name TEXT NOT NULL, arguments TEXT, result TEXT,
            is_error INTEGER NOT NULL DEFAULT 0, timestamp TEXT NOT NULL);
        """
    )
    con.execute(
        "INSERT INTO sessions (session_id, started_at) VALUES ('s1', '2026-01-01T00:00:00Z')"
    )
    # turn order is the canonical sequence; ids ascend in conversation order
    con.execute(
        "INSERT INTO turns (session_id, role, content, timestamp) VALUES ('s1','user','fetch it','t1')"
    )
    con.execute(
        "INSERT INTO turns (session_id, role, content, timestamp, tool_call_id) "
        "VALUES ('s1','tool_call','fetch_user_content(...)','t2','call_1')"
    )
    con.execute(
        "INSERT INTO turns (session_id, role, content, timestamp, tool_call_id) "
        "VALUES ('s1','tool','[content_id: web::https://x.com/a]\nbody','t3','call_1')"
    )
    con.execute(
        "INSERT INTO turns (session_id, role, content, timestamp) VALUES ('s1','assistant','done','t4')"
    )
    con.execute(
        "INSERT INTO turns (session_id, role, content, timestamp, tool_call_id) "
        "VALUES ('s1','tool_call','save_note(...)','t5','call_2')"
    )
    # tool_calls rows, in the same per-session order as the tool_call turns
    con.execute(
        "INSERT INTO tool_calls (session_id, tool_name, arguments, result, is_error, timestamp) "
        'VALUES (\'s1\',\'fetch_user_content\',\'{"url":"https://x.com/a","source_key":"web"}\','
        "'[content_id: web::https://x.com/a]\nbody',0,'t2')"
    )
    con.execute(
        "INSERT INTO tool_calls (session_id, tool_name, arguments, result, is_error, timestamp) "
        "VALUES ('s1','save_note','{\"text\":\"x\"}',NULL,0,'t5')"
    )
    con.commit()
    con.close()


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "sessions.db"
    _legacy_db(path)
    return path


def _rows(db: Path, sql: str) -> list[sqlite3.Row]:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_backfill_creates_events_in_turn_id_order(db: Path) -> None:
    migrate_mod.migrate(db)
    evs = _rows(
        db, "SELECT seq, type, content FROM events WHERE session_id='s1' ORDER BY seq"
    )
    assert [e["seq"] for e in evs] == [1, 2, 3, 4, 5]
    assert [e["type"] for e in evs] == [
        "user_msg",
        "tool_call",
        "tool_result",
        "assistant_msg",
        "tool_call",
    ]
    # message content survives; tool_* events carry none
    assert evs[0]["content"] == "fetch it"
    assert evs[3]["content"] == "done"
    assert evs[1]["content"] is None and evs[2]["content"] is None


def test_backfill_links_tool_call_ref_and_provider_id(db: Path) -> None:
    migrate_mod.migrate(db)
    tcs = _rows(
        db,
        "SELECT id, tool_name, provider_call_id, content_id, quality_flag, "
        "triggering_event_id FROM tool_calls WHERE session_id='s1' ORDER BY id",
    )
    fetch, note = tcs
    assert fetch["provider_call_id"] == "call_1"
    assert fetch["content_id"] == "web::https://x.com/a"
    assert fetch["quality_flag"] == "full"
    assert note["provider_call_id"] == "call_2"
    assert note["quality_flag"] == "unknown"  # result-less

    # tool_call + tool_result events of the fetch both ref the fetch tool_calls row
    fetch_events = _rows(
        db,
        f"SELECT type, tool_call_ref FROM events WHERE tool_call_ref={fetch['id']} ORDER BY seq",
    )
    assert [e["type"] for e in fetch_events] == ["tool_call", "tool_result"]
    # triggering_event_id points at the fetch's tool_call event
    trig = _rows(db, f"SELECT type FROM events WHERE id={fetch['triggering_event_id']}")
    assert trig[0]["type"] == "tool_call"


def test_backfill_is_idempotent(db: Path) -> None:
    migrate_mod.migrate(db)
    migrate_mod.migrate(db)
    n = _rows(db, "SELECT COUNT(*) c FROM events WHERE session_id='s1'")[0]["c"]
    assert n == 5


def test_backfill_handles_pre_v2_turns_without_tool_call_id_column(
    tmp_path: Path,
) -> None:
    # A truly pre-_MIGRATE_TURNS_V2 db: `turns` has no tool_call_id column.
    # Backfill must not abort; provider_call_id stays NULL.
    db = tmp_path / "ancient.db"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE sessions (session_id TEXT PRIMARY KEY, started_at TIMESTAMP NOT NULL,
            ended_at TIMESTAMP, summary TEXT);
        CREATE TABLE turns (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, timestamp TIMESTAMP NOT NULL);
        CREATE TABLE tool_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            tool_name TEXT NOT NULL, arguments TEXT, result TEXT,
            is_error INTEGER NOT NULL DEFAULT 0, timestamp TEXT NOT NULL);
        INSERT INTO sessions (session_id, started_at) VALUES ('s1','t0');
        INSERT INTO turns (session_id, role, content, timestamp) VALUES ('s1','user','hi','t1');
        INSERT INTO turns (session_id, role, content, timestamp) VALUES ('s1','tool_call','fetch(...)','t2');
        INSERT INTO turns (session_id, role, content, timestamp) VALUES ('s1','tool','body','t3');
        INSERT INTO tool_calls (session_id, tool_name, arguments, result, timestamp)
            VALUES ('s1','fetch','{}','body','t2');
        """
    )
    con.commit()
    con.close()

    migrate_mod.migrate(db)  # must not raise
    tc = _rows(db, "SELECT provider_call_id, triggering_event_id FROM tool_calls")[0]
    assert tc["provider_call_id"] is None
    assert tc["triggering_event_id"] is not None
    assert len(_rows(db, "SELECT 1 FROM events WHERE session_id='s1'")) == 3


def test_backfill_links_tool_result_by_provider_id_when_out_of_order(
    tmp_path: Path,
) -> None:
    # Two tool calls whose results arrive out of order. Linking by
    # provider_call_id (not last-seen) keeps each tool_result on its own call.
    db = tmp_path / "ooo.db"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE sessions (session_id TEXT PRIMARY KEY, started_at TIMESTAMP NOT NULL,
            ended_at TIMESTAMP, summary TEXT);
        CREATE TABLE turns (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, timestamp TIMESTAMP NOT NULL,
            tool_call_id TEXT);
        CREATE TABLE tool_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            tool_name TEXT NOT NULL, arguments TEXT, result TEXT,
            is_error INTEGER NOT NULL DEFAULT 0, timestamp TEXT NOT NULL);
        INSERT INTO sessions (session_id, started_at) VALUES ('s1','t0');
        INSERT INTO turns (session_id, role, content, timestamp, tool_call_id)
            VALUES ('s1','tool_call','a(...)','t1','call_a');
        INSERT INTO turns (session_id, role, content, timestamp, tool_call_id)
            VALUES ('s1','tool_call','b(...)','t2','call_b');
        INSERT INTO turns (session_id, role, content, timestamp, tool_call_id)
            VALUES ('s1','tool','res_a','t3','call_a');
        INSERT INTO turns (session_id, role, content, timestamp, tool_call_id)
            VALUES ('s1','tool','res_b','t4','call_b');
        INSERT INTO tool_calls (session_id, tool_name, arguments, result, timestamp)
            VALUES ('s1','a','{}','res_a','t1');
        INSERT INTO tool_calls (session_id, tool_name, arguments, result, timestamp)
            VALUES ('s1','b','{}','res_b','t2');
        """
    )
    con.commit()
    con.close()

    migrate_mod.migrate(db)
    tc_a = _rows(db, "SELECT id FROM tool_calls WHERE tool_name='a'")[0]["id"]
    tc_b = _rows(db, "SELECT id FROM tool_calls WHERE tool_name='b'")[0]["id"]
    # the tool_result event at seq 3 (res_a) must ref call_a's row, not call_b's
    res_events = _rows(
        db,
        "SELECT seq, tool_call_ref FROM events WHERE type='tool_result' ORDER BY seq",
    )
    assert res_events[0]["tool_call_ref"] == tc_a
    assert res_events[1]["tool_call_ref"] == tc_b
