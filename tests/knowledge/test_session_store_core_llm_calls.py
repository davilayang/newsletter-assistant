# tests/knowledge/test_session_store_core_llm_calls.py
#
# Pins the core_llm_calls table + append_core_llm_call / get_core_llm_calls.

import sqlite3

from pathlib import Path

import pytest

from knowledge.session_store import (
    _session_tables_initialised,
    append_core_llm_call,
    create_session,
    get_core_llm_calls,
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


def test_create_table_on_fresh_db(db: Path) -> None:
    create_session("s1", db_path=db)
    cols = _table_columns(db, "core_llm_calls")
    expected = {
        "id",
        "session_id",
        "caller_name",
        "instruction",
        "content",
        "output",
        "schema_name",
        "prompt_label",
        "model_label",
        "is_fallback",
        "duration_ms",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "generation_hash",
        "timestamp",
    }
    assert expected.issubset(set(cols))


def test_append_and_get_roundtrip(db: Path) -> None:
    create_session("s1", db_path=db)
    append_core_llm_call(
        session_id="s1",
        caller_name="extract_content",
        instruction="Extract sections.",
        content="raw article body",
        output="## Topic Card\n{...}",
        model_label="openai/gpt-4.1-mini",
        is_fallback=False,
        schema_name=None,
        prompt_label="v4",
        duration_ms=1234.5,
        input_tokens=2000,
        output_tokens=300,
        cached_tokens=1800,
        generation_hash="abc1234567890def",
        db_path=db,
    )

    rows = get_core_llm_calls("s1", db_path=db)
    assert len(rows) == 1
    r = rows[0]
    assert r.caller_name == "extract_content"
    assert r.instruction == "Extract sections."
    assert r.content == "raw article body"
    assert r.output == "## Topic Card\n{...}"
    assert r.schema_name is None
    assert r.prompt_label == "v4"
    assert r.model_label == "openai/gpt-4.1-mini"
    assert r.is_fallback is False
    assert r.duration_ms == 1234.5
    assert r.input_tokens == 2000
    assert r.output_tokens == 300
    assert r.cached_tokens == 1800
    assert r.generation_hash == "abc1234567890def"


def test_filter_by_caller_name(db: Path) -> None:
    create_session("s1", db_path=db)
    append_core_llm_call(
        session_id="s1",
        caller_name="extract_content",
        instruction="i1",
        content="c1",
        output="o1",
        model_label="m",
        db_path=db,
    )
    append_core_llm_call(
        session_id="s1",
        caller_name="ask_about_content",
        instruction="i2",
        content="c2",
        output="o2",
        model_label="m",
        db_path=db,
    )
    append_core_llm_call(
        session_id="s1",
        caller_name="extract_content",
        instruction="i3",
        content="c3",
        output="o3",
        model_label="m",
        db_path=db,
    )

    extract_only = get_core_llm_calls("s1", caller_name="extract_content", db_path=db)
    assert [r.instruction for r in extract_only] == ["i1", "i3"]


def test_rows_chronological_by_id(db: Path) -> None:
    create_session("s1", db_path=db)
    for n in range(3):
        append_core_llm_call(
            session_id="s1",
            caller_name="extract_content",
            instruction=f"i{n}",
            content=f"c{n}",
            output=f"o{n}",
            model_label="m",
            db_path=db,
        )
    rows = get_core_llm_calls("s1", db_path=db)
    assert [r.instruction for r in rows] == ["i0", "i1", "i2"]


def test_cascade_delete_on_session_drop(db: Path) -> None:
    create_session("s1", db_path=db)
    append_core_llm_call(
        session_id="s1",
        caller_name="extract_content",
        instruction="i",
        content="c",
        output="o",
        model_label="m",
        db_path=db,
    )
    with sqlite3.connect(db) as con:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("DELETE FROM sessions WHERE session_id = 's1'")
    assert get_core_llm_calls("s1", db_path=db) == []


def test_filter_isolates_sessions(db: Path) -> None:
    create_session("s1", db_path=db)
    create_session("s2", db_path=db)
    append_core_llm_call(
        session_id="s1",
        caller_name="extract_content",
        instruction="i_s1",
        content="c",
        output="o",
        model_label="m",
        db_path=db,
    )
    append_core_llm_call(
        session_id="s2",
        caller_name="extract_content",
        instruction="i_s2",
        content="c",
        output="o",
        model_label="m",
        db_path=db,
    )
    s1 = get_core_llm_calls("s1", db_path=db)
    s2 = get_core_llm_calls("s2", db_path=db)
    assert [r.instruction for r in s1] == ["i_s1"]
    assert [r.instruction for r in s2] == ["i_s2"]


def test_explicit_historical_timestamp_for_backfill(db: Path) -> None:
    """Backfill script passes the historical call's timestamp so the row
    sorts correctly relative to the V032_DEPLOY_TS cutoff. Live path
    defaults to `now`."""
    create_session("s1", db_path=db)
    append_core_llm_call(
        session_id="s1",
        caller_name="extract_content",
        instruction="i",
        content="c",
        output="o",
        model_label="m",
        timestamp="2026-05-15T10:00:00+00:00",
        db_path=db,
    )
    rows = get_core_llm_calls("s1", db_path=db)
    assert rows[0].timestamp.isoformat() == "2026-05-15T10:00:00+00:00"
