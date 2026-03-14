# tests/knowledge/test_session_store.py

from pathlib import Path

import pytest

from knowledge.session_store import (
    add_preference,
    append_turn,
    create_session,
    end_session,
    get_last_session_summary,
    get_recent_sessions,
    get_session_turns,
    list_preferences,
    remove_preference,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    return tmp_path / "test_sessions.db"


def test_create_and_list_sessions(db: Path) -> None:
    create_session("s1", db_path=db)
    end_session("s1", summary="Session 1", db_path=db)
    create_session("s2", db_path=db)
    end_session("s2", summary="Session 2", db_path=db)
    sessions = get_recent_sessions(limit=10, db_path=db)
    assert len(sessions) == 2
    assert sessions[0].session_id == "s2"  # newest first


def test_create_session_idempotent(db: Path) -> None:
    create_session("s1", db_path=db)
    create_session("s1", db_path=db)  # should not raise
    end_session("s1", summary="Done", db_path=db)
    sessions = get_recent_sessions(db_path=db)
    assert len(sessions) == 1


def test_end_session_with_summary(db: Path) -> None:
    create_session("s1", db_path=db)
    end_session("s1", summary="Discussed RAG pipelines.", db_path=db)
    sessions = get_recent_sessions(db_path=db)
    assert sessions[0].ended_at is not None
    assert sessions[0].summary == "Discussed RAG pipelines."


def test_append_and_get_turns(db: Path) -> None:
    create_session("s1", db_path=db)
    append_turn("s1", "user", "Hello", db_path=db)
    append_turn("s1", "assistant", "Hi there!", db_path=db)
    append_turn("s1", "user", "What's new?", db_path=db)

    turns = get_session_turns("s1", db_path=db)
    assert len(turns) == 3
    assert turns[0].role == "user"
    assert turns[0].content == "Hello"
    assert turns[1].role == "assistant"
    assert turns[2].content == "What's new?"


def test_get_session_turns_empty(db: Path) -> None:
    create_session("s1", db_path=db)
    turns = get_session_turns("s1", db_path=db)
    assert turns == []


def test_get_last_session_summary_none(db: Path) -> None:
    assert get_last_session_summary(db_path=db) is None


def test_get_last_session_summary(db: Path) -> None:
    create_session("s1", db_path=db)
    end_session("s1", summary="First session", db_path=db)
    create_session("s2", db_path=db)
    end_session("s2", summary="Second session", db_path=db)
    assert get_last_session_summary(db_path=db) == "Second session"


def test_add_and_list_preferences(db: Path) -> None:
    add_preference("Keep summaries to 2-3 sentences", db_path=db)
    add_preference("Tell a joke at the start", db_path=db)
    prefs = list_preferences(db_path=db)
    assert len(prefs) == 2
    assert prefs[0].instruction == "Keep summaries to 2-3 sentences"
    assert prefs[1].instruction == "Tell a joke at the start"


def test_add_preference_dedup(db: Path) -> None:
    id1 = add_preference("Be concise", db_path=db)
    id2 = add_preference("Be concise", db_path=db)
    assert id1 == id2
    assert len(list_preferences(db_path=db)) == 1


def test_remove_preference(db: Path) -> None:
    pref_id = add_preference("Skip sponsors", db_path=db)
    assert len(list_preferences(db_path=db)) == 1
    remove_preference(pref_id, db_path=db)
    assert len(list_preferences(db_path=db)) == 0


def test_remove_preference_nonexistent(db: Path) -> None:
    remove_preference(9999, db_path=db)  # should not raise


def test_list_preferences_empty(db: Path) -> None:
    assert list_preferences(db_path=db) == []
