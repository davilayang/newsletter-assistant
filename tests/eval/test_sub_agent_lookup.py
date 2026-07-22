# tests/eval/test_sub_agent_lookup.py
#
# Pins the (row, source) helper used by replay notebooks to read
# core_llm_calls without wrapper-regex / cross-DB-join.

from pathlib import Path

import pytest

from eval.session_replays.sub_agent_lookup import (
    V032_DEPLOY_TS,
    CallSource,
    CoreLLMCallNotFound,
    _classify,
    get_core_llm_call,
)
from knowledge.session_store import (
    _connect,
    _session_tables_initialised,
    append_core_llm_call,
    get_core_llm_calls,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "test_sessions.db"
    _session_tables_initialised.discard(path)
    return path


def _create_session_at(db: Path, session_id: str, started_at: str) -> None:
    """Create a session row with a backdated `started_at`. `create_session`
    always uses `now`; tests need control to exercise legacy-vs-modern
    classification."""
    with _connect(db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO sessions (session_id, started_at) VALUES (?, ?)",
            (session_id, started_at),
        )


def _append(
    db: Path,
    session_id: str,
    caller: str,
    output: str,
    timestamp: str,
) -> None:
    append_core_llm_call(
        session_id=session_id,
        caller_name=caller,
        instruction=None,
        content="raw content",
        output=output,
        model_label="llm/test",
        timestamp=timestamp,
        db_path=db,
    )


def test_classify_live_when_post_deploy(db: Path) -> None:
    _create_session_at(db, "s1", "2026-06-02T10:00:00+00:00")
    _append(db, "s1", "extract_content", "out", "2026-06-02T10:00:00+00:00")
    rows = get_core_llm_calls("s1", db_path=db)
    assert _classify(rows[0]) == CallSource.LIVE


def test_classify_backfilled_when_pre_deploy(db: Path) -> None:
    _create_session_at(db, "s1", "2026-06-02T10:00:00+00:00")
    _append(db, "s1", "extract_content", "out", "2026-05-15T10:00:00+00:00")
    rows = get_core_llm_calls("s1", db_path=db)
    assert _classify(rows[0]) == CallSource.BACKFILLED


def test_get_returns_first_row_for_turn_index_zero(db: Path) -> None:
    _create_session_at(db, "s1", "2026-05-01T00:00:00+00:00")  # legacy
    _append(db, "s1", "extract_content", "first", "2026-05-15T10:00:00+00:00")
    _append(db, "s1", "extract_content", "second", "2026-05-15T11:00:00+00:00")
    result = get_core_llm_call(
        "s1", caller_name="extract_content", turn_index=0, db_path=db
    )
    assert result is not None
    row, source = result
    assert row.output == "first"
    assert source == CallSource.BACKFILLED


def test_get_returns_nth_row(db: Path) -> None:
    _create_session_at(db, "s1", "2026-05-01T00:00:00+00:00")
    _append(db, "s1", "extract_content", "first", "2026-05-15T10:00:00+00:00")
    _append(db, "s1", "extract_content", "second", "2026-05-15T11:00:00+00:00")
    result = get_core_llm_call(
        "s1", caller_name="extract_content", turn_index=1, db_path=db
    )
    assert result is not None
    assert result[0].output == "second"


def test_get_returns_none_for_legacy_session_without_row(db: Path) -> None:
    _create_session_at(db, "s1", "2026-05-01T00:00:00+00:00")
    # No rows appended (profile_processor / summarize never backfilled)
    result = get_core_llm_call(
        "s1",
        caller_name="profile_processor",
        turn_index=0,
        db_path=db,
        strict_modern=True,
    )
    assert result is None


def test_get_raises_for_modern_session_missing_row(db: Path) -> None:
    _create_session_at(db, "s1", "2026-06-02T10:00:00+00:00")
    with pytest.raises(CoreLLMCallNotFound, match="sink-write loss"):
        get_core_llm_call(
            "s1",
            caller_name="extract_content",
            turn_index=0,
            db_path=db,
            strict_modern=True,
        )


def test_get_returns_none_for_modern_session_when_strict_modern_false(db: Path) -> None:
    _create_session_at(db, "s1", "2026-06-02T10:00:00+00:00")
    result = get_core_llm_call(
        "s1",
        caller_name="extract_content",
        turn_index=0,
        db_path=db,
        strict_modern=False,
    )
    assert result is None


def test_get_filters_by_caller_name(db: Path) -> None:
    _create_session_at(db, "s1", "2026-05-01T00:00:00+00:00")
    _append(db, "s1", "extract_content", "extract_out", "2026-05-15T10:00:00+00:00")
    _append(db, "s1", "ask_about_content", "ask_out", "2026-05-15T10:00:01+00:00")
    extract = get_core_llm_call(
        "s1", caller_name="extract_content", turn_index=0, db_path=db
    )
    ask = get_core_llm_call(
        "s1", caller_name="ask_about_content", turn_index=0, db_path=db
    )
    assert extract is not None and extract[0].output == "extract_out"
    assert ask is not None and ask[0].output == "ask_out"


def test_v032_deploy_ts_constant_pinned() -> None:
    """The cutoff timestamp is load-bearing — provenance classification
    derives from it. Pin against accidental change."""
    assert V032_DEPLOY_TS == "2026-06-01T19:10:13+00:00"
