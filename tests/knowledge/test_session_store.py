# tests/knowledge/test_session_store.py

from pathlib import Path

import pytest

from knowledge.session_store import (
    append_llm_event,
    append_tool_call,
    append_turn,
    create_session,
    delete_session,
    end_session,
    get_last_session_summary,
    get_llm_events,
    get_recent_sessions,
    get_session,
    get_session_turns,
    get_tool_calls,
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


# ── Tool calls ───────────────────────────────────────────────────────────────


def test_append_and_get_tool_calls(db: Path) -> None:
    create_session("s1", db_path=db)
    append_tool_call(
        "s1",
        tool_name="fetch_subscription",
        arguments='{"newsletter": "medium"}',
        result="3 newsletters found",
        db_path=db,
    )
    append_tool_call(
        "s1",
        tool_name="save_note",
        arguments='{"note_text": "test"}',
        result=None,
        is_error=True,
        db_path=db,
    )
    calls = get_tool_calls("s1", db_path=db)
    assert len(calls) == 2
    assert calls[0].tool_name == "fetch_subscription"
    assert calls[0].arguments == '{"newsletter": "medium"}'
    assert calls[0].is_error is False
    assert calls[1].tool_name == "save_note"
    assert calls[1].is_error is True


def test_get_tool_calls_empty(db: Path) -> None:
    create_session("s1", db_path=db)
    assert get_tool_calls("s1", db_path=db) == []


# ── LLM events ──────────────────────────────────────────────────────────────


def test_append_and_get_llm_events(db: Path) -> None:
    create_session("s1", db_path=db)
    append_llm_event(
        "s1",
        model_label="ollama/qwen3.5:35b",
        is_fallback=False,
        ttft_ms=450.0,
        total_ms=2100.0,
        input_tokens=512,
        output_tokens=128,
        db_path=db,
    )
    append_llm_event(
        "s1",
        model_label="openai/gpt-4.1-mini",
        is_fallback=True,
        ttft_ms=320.0,
        total_ms=1800.0,
        db_path=db,
    )
    events = get_llm_events("s1", db_path=db)
    assert len(events) == 2
    assert events[0].model_label == "ollama/qwen3.5:35b"
    assert events[0].is_fallback is False
    assert events[0].ttft_ms == 450.0
    assert events[0].input_tokens == 512
    assert events[1].model_label == "openai/gpt-4.1-mini"
    assert events[1].is_fallback is True
    assert events[1].input_tokens is None  # not provided


def test_get_llm_events_empty(db: Path) -> None:
    create_session("s1", db_path=db)
    assert get_llm_events("s1", db_path=db) == []


# ── Session hashes ───────────────────────────────────────────────────────────


def test_create_session_with_hashes(db: Path) -> None:
    create_session(
        "s1",
        prompt_n_docstrings_hash="abc123",
        model_config_hash="def456",
        db_path=db,
    )
    session = get_session("s1", db_path=db)
    assert session is not None
    assert session.prompt_n_docstrings_hash == "abc123"
    assert session.model_config_hash == "def456"


def test_create_session_without_hashes(db: Path) -> None:
    create_session("s1", db_path=db)
    session = get_session("s1", db_path=db)
    assert session is not None
    assert session.prompt_n_docstrings_hash is None
    assert session.model_config_hash is None
    assert session.main_agent_prompt_label is None


def test_create_session_with_main_agent_prompt_label(db: Path) -> None:
    create_session("s1", main_agent_prompt_label="v1", db_path=db)
    session = get_session("s1", db_path=db)
    assert session is not None
    assert session.main_agent_prompt_label == "v1"


def test_append_llm_event_records_prompt_label(db: Path) -> None:
    create_session("s1", db_path=db)
    append_llm_event(
        "s1", model_label="openai/gpt-4.1-mini", prompt_label="v1", db_path=db
    )
    append_llm_event("s1", model_label="openai/gpt-4.1-mini", db_path=db)
    events = get_llm_events("s1", db_path=db)
    assert events[0].prompt_label == "v1"
    assert events[1].prompt_label is None


# ── Cascade delete ───────────────────────────────────────────────────────────


def test_delete_session_cascades(db: Path) -> None:
    create_session("s1", db_path=db)
    append_turn("s1", "user", "Hello", db_path=db)
    append_tool_call("s1", tool_name="fetch_subscription", db_path=db)
    append_llm_event("s1", model_label="ollama/qwen3.5:35b", db_path=db)

    delete_session("s1", db_path=db)

    assert get_session("s1", db_path=db) is None
    assert get_session_turns("s1", db_path=db) == []
    assert get_tool_calls("s1", db_path=db) == []
    assert get_llm_events("s1", db_path=db) == []


# ── lens_log ────────────────────────────────────────────────────────────────


def test_lens_log_table_created(db: Path) -> None:
    """lens_log table exists after first session-store call against the DB."""
    import sqlite3

    create_session("trigger", db_path=db)

    conn = sqlite3.connect(db)
    try:
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='lens_log'"
        )
        assert cursor.fetchone() is not None
    finally:
        conn.close()


def test_append_lens_log(db: Path) -> None:
    import sqlite3

    from knowledge.session_store import append_lens_log, create_session

    create_session("s1", db_path=db)
    append_lens_log(
        "s1",
        turn_index=0,
        lens="applicability",
        chosen_by="default",
        topic="RAG retrieval",
        db_path=db,
    )

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT session_id, turn_index, lens, chosen_by, topic FROM lens_log"
        ).fetchall()
    finally:
        conn.close()
    assert rows == [("s1", 0, "applicability", "default", "RAG retrieval")]


def test_append_lens_log_topic_optional(db: Path) -> None:
    import sqlite3

    from knowledge.session_store import append_lens_log, create_session

    create_session("s1", db_path=db)
    append_lens_log(
        "s1", turn_index=0, lens="explore", chosen_by="override", db_path=db
    )

    conn = sqlite3.connect(db)
    try:
        topic = conn.execute("SELECT topic FROM lens_log").fetchone()[0]
    finally:
        conn.close()
    assert topic is None


# Facts CRUD, Profile Card (profile_attrs), and is_profile_stale tests live in
# tests/knowledge/test_user_store.py — same DB file, different module ownership.


# ── Policy log (per-turn response policy audit) ─────────────────────────────


def test_policy_log_schema(db: Path) -> None:
    import sqlite3

    create_session("trigger", db_path=db)

    conn = sqlite3.connect(db)
    try:
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='policy_log'"
        )
        assert cursor.fetchone() is not None, "policy_log table should exist"
    finally:
        conn.close()


def test_append_policy_log(db: Path) -> None:
    import sqlite3

    from knowledge.session_store import append_policy_log, create_session

    create_session("s1", db_path=db)
    append_policy_log(
        "s1",
        turn_index=0,
        intent="applicability",
        opening_angle="apply",
        hook_anchor="smallest_transferable_loop",
        next_move_type="guided_reading",
        topic_content_id="c1",
        profile_attr_count=4,
        db_path=db,
    )

    conn = sqlite3.connect(db)
    try:
        row = conn.execute(
            "SELECT session_id, turn_index, intent, opening_angle, hook_anchor, "
            "next_move_type, topic_content_id, profile_attr_count "
            "FROM policy_log"
        ).fetchone()
    finally:
        conn.close()
    assert row == (
        "s1",
        0,
        "applicability",
        "apply",
        "smallest_transferable_loop",
        "guided_reading",
        "c1",
        4,
    )


def test_append_policy_log_optional_fields(db: Path) -> None:
    """topic_content_id and hook_anchor are optional."""
    import sqlite3

    from knowledge.session_store import append_policy_log, create_session

    create_session("s1", db_path=db)
    append_policy_log(
        "s1",
        turn_index=0,
        intent="explain",
        opening_angle="explain",
        hook_anchor=None,
        next_move_type="paraphrase_check",
        topic_content_id=None,
        profile_attr_count=0,
        db_path=db,
    )

    conn = sqlite3.connect(db)
    try:
        row = conn.execute(
            "SELECT topic_content_id, hook_anchor FROM policy_log"
        ).fetchone()
    finally:
        conn.close()
    assert row == (None, None)


def test_append_policy_log_records_topic_prompt_label(db: Path) -> None:
    """`topic_prompt_label` snapshots which extraction prompt produced the
    Topic Card injected this turn. Read back as-stored so downstream
    analytics can group sessions/turns by prompt label without joining
    `topic_attrs` (which would return the CURRENT label, not the label
    at turn time after re-extraction)."""
    import sqlite3

    from knowledge.session_store import append_policy_log, create_session

    create_session("s1", db_path=db)
    append_policy_log(
        "s1",
        turn_index=0,
        intent="applicability",
        opening_angle="apply",
        hook_anchor="core_mechanism",
        next_move_type="guided_reading",
        topic_content_id="c1",
        topic_prompt_label="v5",
        profile_attr_count=4,
        db_path=db,
    )

    conn = sqlite3.connect(db)
    try:
        row = conn.execute(
            "SELECT topic_content_id, topic_prompt_label FROM policy_log"
        ).fetchone()
    finally:
        conn.close()
    assert row == ("c1", "v5")


def test_append_policy_log_topic_prompt_label_defaults_none(db: Path) -> None:
    """Backwards-compatibility: callers that don't pass `topic_prompt_label`
    write NULL — historical rows pre-dating this column also read as NULL.
    Downstream queries filter via `WHERE topic_prompt_label IS NOT NULL`."""
    import sqlite3

    from knowledge.session_store import append_policy_log, create_session

    create_session("s1", db_path=db)
    append_policy_log(
        "s1",
        turn_index=0,
        intent="explain",
        opening_angle="explain",
        hook_anchor=None,
        next_move_type="paraphrase_check",
        topic_content_id=None,
        profile_attr_count=0,
        db_path=db,
    )

    conn = sqlite3.connect(db)
    try:
        row = conn.execute("SELECT topic_prompt_label FROM policy_log").fetchone()
    finally:
        conn.close()
    assert row == (None,)


# is_profile_stale tests live in tests/knowledge/test_user_store.py.
