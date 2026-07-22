# tests/eval/test_replay_tool_rows.py
#
# Pins SessionReplay.turns_with_tool_results() over the events-based
# reconstruction: tool_call + tool rows pair by a shared tool_call_id
# (tool_calls.provider_call_id); calls that never persisted a provider id
# keep tool_call_id NULL so the consumer can fall back to corpus
# reconstruction.

from pathlib import Path

import pytest

from eval.session_replays.session import SessionReplay
from knowledge.session_store import (
    _session_tables_initialised,
    create_session,
    record_message,
    record_tool_call,
)


@pytest.fixture()
def replay_dbs(tmp_path: Path) -> tuple[Path, Path]:
    sessions_db = tmp_path / "sessions.db"
    corpus_db = tmp_path / "corpus.db"
    _session_tables_initialised.discard(sessions_db)
    return sessions_db, corpus_db


def test_turns_with_tool_results_pairs_by_tool_call_id(
    replay_dbs: tuple[Path, Path],
) -> None:
    sessions_db, corpus_db = replay_dbs
    create_session("s1", db_path=sessions_db)
    record_message("s1", "user", "fetch the medium article", db_path=sessions_db)
    record_tool_call(
        "s1",
        tool_name="fetch_user_content",
        arguments='{"url": "https://x"}',
        result="extracted markdown body",
        provider_call_id="call_abc",
        db_path=sessions_db,
    )
    record_message("s1", "assistant", "here is the summary", db_path=sessions_db)

    rows = SessionReplay(
        "s1",
        sessions_db_path=sessions_db,
        corpus_db_path=corpus_db,
    ).turns_with_tool_results()

    assert [r["role"] for r in rows] == ["user", "tool_call", "tool", "assistant"]
    by_call_id = {r["tool_call_id"]: r for r in rows if r["role"] == "tool"}
    assert by_call_id["call_abc"]["content"] == "extracted markdown body"
    tool_call_row = next(r for r in rows if r["role"] == "tool_call")
    assert tool_call_row["tool_call_id"] == "call_abc"
    assert rows[0]["tool_call_id"] is None
    assert rows[-1]["tool_call_id"] is None


def test_turns_with_tool_results_without_provider_id_keeps_null(
    replay_dbs: tuple[Path, Path],
) -> None:
    # A call that never persisted a provider id (e.g. backfilled from a
    # pre-_MIGRATE_TURNS_V2 session) must keep tool_call_id NULL so the
    # consumer falls back to corpus reconstruction.
    sessions_db, corpus_db = replay_dbs
    create_session("legacy", db_path=sessions_db)
    record_tool_call(
        "legacy",
        tool_name="fetch_user_content",
        arguments='{"url": "https://x"}',
        result="body",
        db_path=sessions_db,
    )

    rows = SessionReplay(
        "legacy",
        sessions_db_path=sessions_db,
        corpus_db_path=corpus_db,
    ).turns_with_tool_results()

    assert [r["role"] for r in rows] == ["tool_call", "tool"]
    assert all(r["tool_call_id"] is None for r in rows)
