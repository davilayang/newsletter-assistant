# tests/knowledge/test_session_store.py

from pathlib import Path

import pytest

from knowledge.session_store import (
    add_preference,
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


# ── Tool calls ───────────────────────────────────────────────────────────────


def test_append_and_get_tool_calls(db: Path) -> None:
    create_session("s1", db_path=db)
    append_tool_call(
        "s1",
        tool_name="list_newsletters",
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
    assert calls[0].tool_name == "list_newsletters"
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


# ── Cascade delete ───────────────────────────────────────────────────────────


def test_delete_session_cascades(db: Path) -> None:
    create_session("s1", db_path=db)
    append_turn("s1", "user", "Hello", db_path=db)
    append_tool_call("s1", tool_name="list_newsletters", db_path=db)
    append_llm_event("s1", model_label="ollama/qwen3.5:35b", db_path=db)

    delete_session("s1", db_path=db)

    assert get_session("s1", db_path=db) is None
    assert get_session_turns("s1", db_path=db) == []
    assert get_tool_calls("s1", db_path=db) == []
    assert get_llm_events("s1", db_path=db) == []


# ── Facts CRUD ───────────────────────────────────────────────────────────────


def test_add_fact_round_trip(db: Path) -> None:
    from knowledge.session_store import add_fact, list_facts

    fact_id = add_fact(
        relation="role",
        object="data engineer",
        db_path=db,
    )
    assert fact_id > 0

    facts = list_facts(db_path=db)
    assert len(facts) == 1
    assert facts[0].id == fact_id
    assert facts[0].subject == "user"
    assert facts[0].relation == "role"
    assert facts[0].object == "data engineer"
    assert facts[0].weight == 1.0
    assert facts[0].source == "user"
    assert facts[0].valid_to is None


def test_add_fact_idempotent(db: Path) -> None:
    from knowledge.session_store import add_fact, list_facts

    id1 = add_fact(relation="role", object="data engineer", db_path=db)
    id2 = add_fact(relation="role", object="data engineer", db_path=db)
    assert id1 == id2  # same fact, same id
    assert len(list_facts(db_path=db)) == 1


def test_add_fact_appends_history(db: Path) -> None:
    import sqlite3

    from knowledge.session_store import add_fact

    fact_id = add_fact(relation="role", object="data engineer", db_path=db)

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT fact_id, action, new_subject, new_relation, new_object "
            "FROM facts_history ORDER BY id"
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 1
    assert rows[0] == (fact_id, "add", "user", "role", "data engineer")


def test_update_fact_appends_history(db: Path) -> None:
    import sqlite3

    from knowledge.session_store import add_fact, list_facts, update_fact

    fact_id = add_fact(relation="role", object="data engineer", db_path=db)
    update_fact(fact_id, object="ML engineer", db_path=db)

    facts = list_facts(db_path=db)
    assert facts[0].object == "ML engineer"

    conn = sqlite3.connect(db)
    try:
        history = conn.execute(
            "SELECT action, old_object, new_object FROM facts_history ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    assert history == [
        ("add", None, "data engineer"),
        ("update", "data engineer", "ML engineer"),
    ]


def test_remove_fact_appends_history(db: Path) -> None:
    import sqlite3

    from knowledge.session_store import add_fact, list_facts, remove_fact

    fact_id = add_fact(relation="role", object="data engineer", db_path=db)
    remove_fact(fact_id, db_path=db)

    assert list_facts(db_path=db) == []

    conn = sqlite3.connect(db)
    try:
        history = conn.execute(
            "SELECT action, old_object FROM facts_history ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    assert history == [("add", None), ("remove", "data engineer")]


def test_remove_nonexistent_fact_is_noop(db: Path) -> None:
    from knowledge.session_store import remove_fact

    remove_fact(99999, db_path=db)  # should not raise


def test_update_fact_nonexistent_raises(db: Path) -> None:
    from knowledge.session_store import update_fact

    with pytest.raises(ValueError):
        update_fact(99999, object="x", db_path=db)


def test_update_fact_nonexistent_raises_even_with_no_changes(db: Path) -> None:
    """update_fact must verify existence regardless of whether fields are provided."""
    from knowledge.session_store import update_fact

    with pytest.raises(ValueError):
        update_fact(99999, db_path=db)


def test_touch_fact_updates_last_used(db: Path) -> None:
    from knowledge.session_store import add_fact, list_facts, touch_fact

    fact_id = add_fact(relation="role", object="data engineer", db_path=db)
    assert list_facts(db_path=db)[0].last_used_at is None

    touch_fact(fact_id, db_path=db)
    assert list_facts(db_path=db)[0].last_used_at is not None


def test_list_facts_filters_by_relation(db: Path) -> None:
    from knowledge.session_store import add_fact, list_facts

    add_fact(relation="role", object="data engineer", db_path=db)
    add_fact(relation="project", object="dbt redesign", db_path=db)
    add_fact(relation="curiosity", object="LLM evals", db_path=db)

    assert len(list_facts(db_path=db)) == 3
    assert len(list_facts(relations=["role"], db_path=db)) == 1
    assert len(list_facts(relations=["role", "project"], db_path=db)) == 2


def test_get_facts_by_ids_preserves_order(db: Path) -> None:
    from knowledge.session_store import add_fact, get_facts_by_ids

    id_a = add_fact(relation="role", object="A", db_path=db)
    id_b = add_fact(relation="role", object="B", db_path=db)
    id_c = add_fact(relation="role", object="C", db_path=db)

    rows = get_facts_by_ids([id_c, id_a, id_b], db_path=db)
    assert [r.object for r in rows] == ["C", "A", "B"]


def test_get_facts_by_ids_skips_missing(db: Path) -> None:
    from knowledge.session_store import add_fact, get_facts_by_ids

    id_a = add_fact(relation="role", object="A", db_path=db)
    rows = get_facts_by_ids([id_a, 99999], db_path=db)
    assert len(rows) == 1
    assert rows[0].object == "A"


def test_phase1_tables_created(db: Path) -> None:
    """facts, facts_history, lens_log tables exist after first connection."""
    import sqlite3

    # Trigger initialisation by calling any function that opens the DB
    create_session("trigger", db_path=db)

    conn = sqlite3.connect(db)
    try:
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('facts', 'facts_history', 'lens_log')"
        )
        tables = {row[0] for row in cursor.fetchall()}

        cursor = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND name='uq_facts_current'"
        )
        index_row = cursor.fetchone()
    finally:
        conn.close()

    assert tables == {"facts", "facts_history", "lens_log"}
    assert index_row is not None, "uq_facts_current partial index should exist"
    assert (
        "valid_to IS NULL" in index_row[0]
    ), "uq_facts_current should be a partial index WHERE valid_to IS NULL"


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


# ── Preferences → Facts migration ───────────────────────────────────────────


def test_migrate_preferences_to_facts(db: Path) -> None:
    from knowledge.session_store import (
        add_preference,
        list_facts,
        migrate_preferences_to_facts,
    )

    # Seed the preferences table
    add_preference("speak concisely", db_path=db)
    add_preference("default to critical lens for ML papers", db_path=db)

    migrated = migrate_preferences_to_facts(db_path=db)
    assert migrated == 2

    facts = list_facts(relations=["preference"], db_path=db)
    objects = sorted(f.object for f in facts)
    assert objects == [
        "default to critical lens for ML papers",
        "speak concisely",
    ]
    sources = {f.source for f in facts}
    assert sources == {"migrated"}


def test_migrate_preferences_is_idempotent(db: Path) -> None:
    from knowledge.session_store import (
        add_preference,
        list_facts,
        migrate_preferences_to_facts,
    )

    add_preference("speak concisely", db_path=db)
    n1 = migrate_preferences_to_facts(db_path=db)
    n2 = migrate_preferences_to_facts(db_path=db)  # second run is no-op

    assert n1 == 1
    assert n2 == 0
    assert len(list_facts(relations=["preference"], db_path=db)) == 1


def test_migrate_preferences_writes_history_with_changed_by(db: Path) -> None:
    """Migration history rows record changed_by='migration', not 'user'."""
    import sqlite3

    from knowledge.session_store import add_preference, migrate_preferences_to_facts

    add_preference("be concise", db_path=db)
    migrate_preferences_to_facts(db_path=db)

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT action, new_relation, new_object, changed_by FROM facts_history"
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 1
    assert rows[0] == ("add", "preference", "be concise", "migration")


def test_migrate_preferences_preserves_originals(db: Path) -> None:
    """The preferences table is not deleted by migration (30-day safety net)."""
    from knowledge.session_store import (
        add_preference,
        list_preferences,
        migrate_preferences_to_facts,
    )

    add_preference("speak concisely", db_path=db)
    migrate_preferences_to_facts(db_path=db)

    # Original preferences row still present
    prefs = list_preferences(db_path=db)
    assert len(prefs) == 1
    assert prefs[0].instruction == "speak concisely"


def test_migrate_preferences_empty_table(db: Path) -> None:
    """Migration on an empty preferences table is a 0-count no-op."""
    from knowledge.session_store import list_facts, migrate_preferences_to_facts

    migrated = migrate_preferences_to_facts(db_path=db)
    assert migrated == 0
    assert list_facts(relations=["preference"], db_path=db) == []
