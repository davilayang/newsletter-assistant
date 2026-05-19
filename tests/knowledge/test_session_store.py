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


# ── Profile Card (profile_attrs) ────────────────────────────────────────────


def test_profile_attrs_schema(db: Path) -> None:
    """profile_attrs table + partial unique index on (user_subject, attribute)
    WHERE valid_to IS NULL — many closed-out rows per attribute allowed."""
    import sqlite3

    create_session("trigger", db_path=db)

    conn = sqlite3.connect(db)
    try:
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='profile_attrs'"
        )
        assert cursor.fetchone() is not None, "profile_attrs table should exist"

        cursor = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND name='idx_profile_attrs_current'"
        )
        index_row = cursor.fetchone()
    finally:
        conn.close()

    assert index_row is not None, "idx_profile_attrs_current should exist"
    assert "valid_to IS NULL" in index_row[0], "must be partial index"


def test_get_profile_card_empty(db: Path) -> None:
    from knowledge.session_store import get_profile_card

    create_session("trigger", db_path=db)
    assert get_profile_card(db_path=db) == {}


def test_get_profile_card_excludes_closed_rows(db: Path) -> None:
    from knowledge.session_store import apply_profile_diff, get_profile_card

    apply_profile_diff(
        {"role": "data scientist"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )
    # Close it out by writing a new card without the attribute
    apply_profile_diff(
        {},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )
    assert get_profile_card(db_path=db) == {}


def test_apply_profile_diff_first_time(db: Path) -> None:
    from knowledge.session_store import apply_profile_diff, get_profile_card

    apply_profile_diff(
        {"role": "data scientist", "project": "voice agent"},
        source_fact_ids=[1, 2],
        generator_version="v1.0",
        db_path=db,
    )
    card = get_profile_card(db_path=db)
    assert card == {"role": "data scientist", "project": "voice agent"}


def test_apply_profile_diff_idempotent_when_unchanged(db: Path) -> None:
    """Same inputs twice → no extra rows written, no false history churn."""
    import sqlite3

    from knowledge.session_store import apply_profile_diff

    apply_profile_diff(
        {"role": "data scientist"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )
    conn = sqlite3.connect(db)
    try:
        before = conn.execute("SELECT COUNT(*) FROM profile_attrs").fetchone()[0]
    finally:
        conn.close()

    apply_profile_diff(
        {"role": "data scientist"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )
    conn = sqlite3.connect(db)
    try:
        after = conn.execute("SELECT COUNT(*) FROM profile_attrs").fetchone()[0]
    finally:
        conn.close()
    assert before == after


def test_apply_profile_diff_closes_changed_attr(db: Path) -> None:
    """Changed value → old row closed, new inserted; other attrs untouched."""
    import sqlite3

    from knowledge.session_store import apply_profile_diff, get_profile_card

    apply_profile_diff(
        {"role": "data scientist", "project": "voice agent"},
        source_fact_ids=[1, 2],
        generator_version="v1.0",
        db_path=db,
    )
    apply_profile_diff(
        {"role": "ML engineer", "project": "voice agent"},
        source_fact_ids=[1, 2],
        generator_version="v1.0",
        db_path=db,
    )
    card = get_profile_card(db_path=db)
    assert card == {"role": "ML engineer", "project": "voice agent"}

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT attribute, value, valid_to FROM profile_attrs "
            "WHERE attribute = 'role' ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 2
    assert rows[0][1] == "data scientist" and rows[0][2] is not None  # closed
    assert rows[1][1] == "ML engineer" and rows[1][2] is None  # current


def test_apply_profile_diff_closes_dropped_attr(db: Path) -> None:
    """Attr present in current but absent in new → closed; no replacement."""
    from knowledge.session_store import apply_profile_diff, get_profile_card

    apply_profile_diff(
        {"role": "data scientist", "preference": "concise"},
        source_fact_ids=[1, 2],
        generator_version="v1.0",
        db_path=db,
    )
    apply_profile_diff(
        {"role": "data scientist"},  # preference dropped
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )
    assert get_profile_card(db_path=db) == {"role": "data scientist"}


def test_apply_profile_diff_persists_source_fact_ids_and_version(db: Path) -> None:
    """New rows carry source_fact_ids (JSON) and generator_version."""
    import json
    import sqlite3

    from knowledge.session_store import apply_profile_diff

    apply_profile_diff(
        {"role": "data scientist"},
        source_fact_ids=[7, 11, 13],
        generator_version="v1.0",
        db_path=db,
    )
    conn = sqlite3.connect(db)
    try:
        row = conn.execute(
            "SELECT source_fact_ids, generator_version FROM profile_attrs "
            "WHERE attribute = 'role' AND valid_to IS NULL"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    assert json.loads(row[0]) == [7, 11, 13]
    assert row[1] == "v1.0"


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


# ── is_profile_stale ────────────────────────────────────────────────────────
#
# Background: the frontend container has no LLM stack, so the daemon-thread
# regen fired from session_store.add_fact silently fails on UI writes. The
# fix is a session-start re-check in the agent (which DOES have the LLM
# stack): if facts have changed since the last profile_attrs regen, fire
# regeneration fresh. is_profile_stale is the cheap predicate that gates it.


def test_is_profile_stale_no_facts(db: Path) -> None:
    """No facts, no profile_attrs → not stale (nothing to regenerate)."""
    from knowledge.session_store import is_profile_stale

    assert is_profile_stale(db_path=db) is False


def test_is_profile_stale_facts_no_profile(db: Path) -> None:
    """Facts exist, profile_attrs empty → stale (UI added facts, no regen ran)."""
    from knowledge.session_store import add_fact, is_profile_stale

    add_fact("role", "data scientist", db_path=db)

    assert is_profile_stale(db_path=db) is True


def test_is_profile_stale_fact_newer_than_profile(db: Path) -> None:
    """Fact added after the last regen → stale."""
    import time

    from knowledge.session_store import (
        add_fact,
        apply_profile_diff,
        is_profile_stale,
    )

    apply_profile_diff(
        {"role": "engineer"},
        source_fact_ids=[],
        generator_version="v1.0",
        db_path=db,
    )
    # ISO timestamps are second-precision in this DB; sleep one second so
    # the new fact's created_at exceeds the profile's generated_at.
    time.sleep(1.1)
    add_fact("project", "voice agent", db_path=db)

    assert is_profile_stale(db_path=db) is True


def test_is_profile_stale_profile_newer_than_fact(db: Path) -> None:
    """Last regen happened after the last fact change → not stale."""
    import time

    from knowledge.session_store import (
        add_fact,
        apply_profile_diff,
        is_profile_stale,
    )

    add_fact("role", "data scientist", db_path=db)
    time.sleep(1.1)
    apply_profile_diff(
        {"role": "data scientist"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )

    assert is_profile_stale(db_path=db) is False
