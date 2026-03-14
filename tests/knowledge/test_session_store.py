# tests/knowledge/test_session_store.py

from pathlib import Path

import pytest

from knowledge.session_store import (
    append_turn,
    create_session,
    delete_preference,
    end_session,
    get_all_preferences,
    get_last_session_summary,
    get_preference,
    get_recent_sessions,
    get_session_turns,
    set_preference,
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


def test_set_and_get_preference(db: Path) -> None:
    set_preference("summary_style", "bullet points", db_path=db)
    assert get_preference("summary_style", db_path=db) == "bullet points"


def test_preference_upsert(db: Path) -> None:
    set_preference("style", "verbose", db_path=db)
    set_preference("style", "concise", db_path=db)
    assert get_preference("style", db_path=db) == "concise"


def test_get_preference_missing(db: Path) -> None:
    assert get_preference("nonexistent", db_path=db) is None


def test_get_all_preferences(db: Path) -> None:
    set_preference("a", "1", db_path=db)
    set_preference("b", "2", db_path=db)
    prefs = get_all_preferences(db_path=db)
    assert prefs == {"a": "1", "b": "2"}


def test_get_all_preferences_empty(db: Path) -> None:
    assert get_all_preferences(db_path=db) == {}


def test_delete_preference(db: Path) -> None:
    set_preference("style", "concise", db_path=db)
    assert get_preference("style", db_path=db) == "concise"
    delete_preference("style", db_path=db)
    assert get_preference("style", db_path=db) is None


def test_delete_preference_nonexistent(db: Path) -> None:
    delete_preference("no_such_key", db_path=db)  # should not raise
