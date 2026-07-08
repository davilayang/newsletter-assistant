# tests/knowledge/test_session_store_events.py
#
# Pins the events-log schema + the atomic event writers that replace the
# overloaded `turns` table (Phase-0 of the sessions/events/tool_calls refactor).

import sqlite3

from pathlib import Path

import pytest

from knowledge.session_store import (
    _session_tables_initialised,
    append_event,
    create_session,
    record_tool_call,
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


def test_fresh_db_has_events_table(db: Path) -> None:
    create_session("s1", db_path=db)
    cols = _table_columns(db, "events")
    assert {
        "id",
        "session_id",
        "seq",
        "timestamp",
        "type",
        "content",
        "tool_call_ref",
    } <= set(cols)


def test_fresh_db_tool_calls_has_new_columns(db: Path) -> None:
    create_session("s1", db_path=db)
    cols = set(_table_columns(db, "tool_calls"))
    assert {
        "provider_call_id",
        "content_id",
        "quality_flag",
        "triggering_event_id",
    } <= cols


def test_legacy_db_gains_events_and_tool_calls_cols(tmp_path: Path) -> None:
    # A pre-refactor sessions.db has no `events` table and an un-enriched
    # `tool_calls`. Opening it through the store must add both via the
    # in-_connect ALTER/CREATE-IF-NOT-EXISTS path.
    db = tmp_path / "legacy_sessions.db"
    with sqlite3.connect(db) as con:
        con.execute(
            "CREATE TABLE sessions (session_id TEXT PRIMARY KEY, "
            "started_at TIMESTAMP NOT NULL, ended_at TIMESTAMP, summary TEXT)"
        )
        con.execute(
            "CREATE TABLE tool_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "session_id TEXT NOT NULL, tool_name TEXT NOT NULL, arguments TEXT, "
            "result TEXT, is_error INTEGER NOT NULL DEFAULT 0, timestamp TEXT NOT NULL)"
        )
    _session_tables_initialised.discard(db)
    create_session("s1", db_path=db)

    tables = {
        r[0]
        for r in sqlite3.connect(db)
        .execute("SELECT name FROM sqlite_master WHERE type='table'")
        .fetchall()
    }
    assert "events" in tables
    assert {
        "provider_call_id",
        "content_id",
        "quality_flag",
        "triggering_event_id",
    } <= set(_table_columns(db, "tool_calls"))


def test_append_event_allocates_monotonic_seq(db: Path) -> None:
    create_session("s1", db_path=db)
    e1 = append_event("s1", type="user_msg", content="hi", db_path=db)
    e2 = append_event("s1", type="assistant_msg", content="hello", db_path=db)
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT id, seq, type, content FROM events WHERE session_id='s1' ORDER BY seq"
        ).fetchall()
    assert [r["seq"] for r in rows] == [1, 2]
    assert [r["id"] for r in rows] == [e1, e2]
    assert [r["type"] for r in rows] == ["user_msg", "assistant_msg"]
    assert [r["content"] for r in rows] == ["hi", "hello"]


def test_append_event_seq_is_per_session(db: Path) -> None:
    create_session("s1", db_path=db)
    create_session("s2", db_path=db)
    append_event("s1", type="user_msg", content="a", db_path=db)
    append_event("s2", type="user_msg", content="b", db_path=db)
    with sqlite3.connect(db) as con:
        s1 = con.execute("SELECT seq FROM events WHERE session_id='s1'").fetchone()[0]
        s2 = con.execute("SELECT seq FROM events WHERE session_id='s2'").fetchone()[0]
    assert s1 == 1 and s2 == 1


def test_append_event_stores_tool_call_ref(db: Path) -> None:
    create_session("s1", db_path=db)
    with sqlite3.connect(db) as con:
        tc_id = con.execute(
            "INSERT INTO tool_calls (session_id, tool_name, timestamp) "
            "VALUES ('s1', 'fetch', 'now') RETURNING id"
        ).fetchone()[0]
        con.commit()
    eid = append_event("s1", type="tool_call", tool_call_ref=tc_id, db_path=db)
    with sqlite3.connect(db) as con:
        ref = con.execute(
            "SELECT tool_call_ref FROM events WHERE id=?", (eid,)
        ).fetchone()[0]
    assert ref == tc_id


_FETCH_ARGS = '{"url":"https://x.com/a","source_key":"web"}'
_FETCH_RESULT = "[content_id: web::https://x.com/a]\n# Article body"


def _events(db: Path, session_id: str) -> list[sqlite3.Row]:
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        return con.execute(
            "SELECT * FROM events WHERE session_id=? ORDER BY seq", (session_id,)
        ).fetchall()


def test_record_tool_call_enriches_tool_calls_row(db: Path) -> None:
    from knowledge.session_store import record_tool_call

    create_session("s1", db_path=db)
    tc_id = record_tool_call(
        "s1",
        tool_name="fetch_user_content",
        arguments=_FETCH_ARGS,
        result=_FETCH_RESULT,
        is_error=False,
        provider_call_id="call_abc",
        db_path=db,
    )
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        tc = con.execute("SELECT * FROM tool_calls WHERE id=?", (tc_id,)).fetchone()
    assert tc["provider_call_id"] == "call_abc"
    assert tc["content_id"] == "web::https://x.com/a"
    assert tc["quality_flag"] == "full"
    assert tc["triggering_event_id"] is not None


def test_record_tool_call_emits_paired_events(db: Path) -> None:
    from knowledge.session_store import record_tool_call

    create_session("s1", db_path=db)
    tc_id = record_tool_call(
        "s1",
        tool_name="fetch_user_content",
        arguments=_FETCH_ARGS,
        result=_FETCH_RESULT,
        provider_call_id="call_abc",
        db_path=db,
    )
    evs = _events(db, "s1")
    assert [e["type"] for e in evs] == ["tool_call", "tool_result"]
    assert all(e["tool_call_ref"] == tc_id for e in evs)
    assert all(e["content"] is None for e in evs)
    # triggering_event_id points at the tool_call event, not the result event
    with sqlite3.connect(db) as con:
        trig = con.execute(
            "SELECT triggering_event_id FROM tool_calls WHERE id=?", (tc_id,)
        ).fetchone()[0]
    assert trig == evs[0]["id"]


def test_record_tool_call_no_result_emits_only_call_event(db: Path) -> None:
    from knowledge.session_store import record_tool_call

    create_session("s1", db_path=db)
    record_tool_call(
        "s1", tool_name="save_note", arguments='{"text":"x"}', result=None, db_path=db
    )
    evs = _events(db, "s1")
    assert [e["type"] for e in evs] == ["tool_call"]


def test_record_tool_call_dual_writes_legacy_turns(db: Path) -> None:
    from knowledge.session_store import record_tool_call

    create_session("s1", db_path=db)
    record_tool_call(
        "s1",
        tool_name="fetch_user_content",
        arguments=_FETCH_ARGS,
        result=_FETCH_RESULT,
        provider_call_id="call_abc",
        db_path=db,
    )
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        turns = con.execute(
            "SELECT role, content, tool_call_id FROM turns WHERE session_id='s1' ORDER BY id"
        ).fetchall()
    assert [t["role"] for t in turns] == ["tool_call", "tool"]
    assert turns[0]["content"].startswith("fetch_user_content(")
    assert turns[1]["content"] == _FETCH_RESULT
    assert all(t["tool_call_id"] == "call_abc" for t in turns)


def test_record_tool_call_error_flags_and_prefixes(db: Path) -> None:
    from knowledge.session_store import record_tool_call

    create_session("s1", db_path=db)
    tc_id = record_tool_call(
        "s1",
        tool_name="fetch_user_content",
        arguments=_FETCH_ARGS,
        result="boom",
        is_error=True,
        db_path=db,
    )
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        qf = con.execute(
            "SELECT quality_flag FROM tool_calls WHERE id=?", (tc_id,)
        ).fetchone()[0]
        tool_turn = con.execute(
            "SELECT content FROM turns WHERE session_id='s1' AND role='tool'"
        ).fetchone()[0]
    assert qf == "error"
    assert tool_turn == "[TOOL ERROR]\nboom"


def test_record_message_writes_turn_and_event(db: Path) -> None:
    from knowledge.session_store import record_message

    create_session("s1", db_path=db)
    record_message("s1", "user", "what's new?", db_path=db)
    record_message("s1", "assistant", "here you go", db_path=db)
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        turns = con.execute(
            "SELECT role, content FROM turns WHERE session_id='s1' ORDER BY id"
        ).fetchall()
    evs = _events(db, "s1")
    assert [t["role"] for t in turns] == ["user", "assistant"]
    assert [e["type"] for e in evs] == ["user_msg", "assistant_msg"]
    assert [e["content"] for e in evs] == ["what's new?", "here you go"]
    assert [e["seq"] for e in evs] == [1, 2]


def test_record_message_raises_when_session_missing(db: Path) -> None:
    from knowledge.session_store import record_message

    _session_tables_initialised.discard(db)
    with pytest.raises(sqlite3.IntegrityError):
        record_message("ghost", "user", "nobody home", db_path=db)


def test_delete_session_clears_events(db: Path) -> None:
    from knowledge.session_store import delete_session, record_message

    create_session("s1", db_path=db)
    record_message("s1", "user", "hi", db_path=db)
    assert len(_events(db, "s1")) == 1
    delete_session("s1", db_path=db)
    assert _events(db, "s1") == []


def test_record_tool_call_raises_when_session_missing(db: Path) -> None:
    # Contract the agent's on_tools_executed guard depends on: a late tool
    # exec after the session row is deleted raises (FK), not silently writes.
    _session_tables_initialised.discard(db)
    with pytest.raises(sqlite3.IntegrityError):
        record_tool_call("ghost", tool_name="fetch", db_path=db)


def test_events_has_group_id_column(db: Path) -> None:
    create_session("s1", db_path=db)
    assert "group_id" in _table_columns(db, "events")


def test_record_tool_call_stamps_group_id_on_both_events(db: Path) -> None:
    # A parallel batch: two calls sharing one group_id collapse to one
    # assistant message at replay time.
    create_session("s1", db_path=db)
    record_tool_call(
        "s1",
        tool_name="a",
        arguments="{}",
        result="ra",
        provider_call_id="c1",
        group_id="batch1",
        db_path=db,
    )
    record_tool_call(
        "s1",
        tool_name="b",
        arguments="{}",
        result="rb",
        provider_call_id="c2",
        group_id="batch1",
        db_path=db,
    )
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        gids = [
            r["group_id"]
            for r in con.execute(
                "SELECT group_id FROM events WHERE session_id='s1' ORDER BY seq"
            )
        ]
    # 4 events (call,result,call,result) all in the same batch
    assert gids == ["batch1", "batch1", "batch1", "batch1"]


def test_record_tool_call_group_id_defaults_null(db: Path) -> None:
    create_session("s1", db_path=db)
    record_tool_call("s1", tool_name="a", arguments="{}", result="ra", db_path=db)
    with sqlite3.connect(db) as con:
        gid = con.execute(
            "SELECT group_id FROM events WHERE type='tool_call'"
        ).fetchone()[0]
    assert gid is None


def test_events_agent_column_written_and_null_by_default(db: Path) -> None:
    """`events.agent` attributes rows to a subagent (e.g. 'coach'); NULL = main agent."""
    create_session("s1", db_path=db)
    append_event(
        "s1", type="assistant_msg", content="coach q1", agent="coach", db_path=db
    )
    append_event("s1", type="assistant_msg", content="main reply", db_path=db)
    with sqlite3.connect(db) as con:
        rows = con.execute(
            "SELECT content, agent FROM events WHERE session_id='s1' ORDER BY seq"
        ).fetchall()
    assert rows == [("coach q1", "coach"), ("main reply", None)]


def test_record_message_carries_agent_to_events(db: Path) -> None:
    """record_message(agent='coach') attributes the events row; turns row unaffected."""
    from knowledge.session_store import record_message

    create_session("s1", db_path=db)
    record_message("s1", "assistant", "coach question", agent="coach", db_path=db)
    with sqlite3.connect(db) as con:
        agent = con.execute(
            "SELECT agent FROM events WHERE session_id='s1' AND type='assistant_msg'"
        ).fetchone()[0]
    assert agent == "coach"


def test_record_tool_call_carries_agent_to_events(db: Path) -> None:
    """record_tool_call(agent='coach') attributes both tool_call and tool_result events."""
    create_session("s1", db_path=db)
    record_tool_call(
        "s1",
        tool_name="finish_coaching",
        arguments="{}",
        result="done",
        agent="coach",
        db_path=db,
    )
    with sqlite3.connect(db) as con:
        rows = con.execute(
            "SELECT type, agent FROM events WHERE session_id='s1' ORDER BY seq"
        ).fetchall()
    assert rows == [("tool_call", "coach"), ("tool_result", "coach")]
