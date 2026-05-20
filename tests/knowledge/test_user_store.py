# tests/knowledge/test_user_store.py
#
# Covers user-level data ownership (`knowledge.user_store`): facts CRUD,
# facts_history audit, canonical Profile Card, staleness predicate.
# Sibling tests in `test_session_store.py` cover per-session audit on
# the same DB file.

from pathlib import Path

import pytest

from knowledge.user_store import (
    add_fact,
    apply_profile_diff,
    get_facts_by_ids,
    get_profile_card,
    is_profile_stale,
    list_facts,
    remove_fact,
    touch_fact,
    update_fact,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    return tmp_path / "test_user.db"


# ── Facts CRUD ───────────────────────────────────────────────────────────────


def test_add_fact_round_trip(db: Path) -> None:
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
    id1 = add_fact(relation="role", object="data engineer", db_path=db)
    id2 = add_fact(relation="role", object="data engineer", db_path=db)
    assert id1 == id2  # same fact, same id
    assert len(list_facts(db_path=db)) == 1


def test_add_fact_appends_history(db: Path) -> None:
    import sqlite3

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
    remove_fact(99999, db_path=db)  # should not raise


def test_update_fact_nonexistent_raises(db: Path) -> None:
    with pytest.raises(ValueError):
        update_fact(99999, object="x", db_path=db)


def test_update_fact_nonexistent_raises_even_with_no_changes(db: Path) -> None:
    """update_fact must verify existence regardless of whether fields are provided."""
    with pytest.raises(ValueError):
        update_fact(99999, db_path=db)


def test_touch_fact_updates_last_used(db: Path) -> None:
    fact_id = add_fact(relation="role", object="data engineer", db_path=db)
    assert list_facts(db_path=db)[0].last_used_at is None

    touch_fact(fact_id, db_path=db)
    assert list_facts(db_path=db)[0].last_used_at is not None


def test_list_facts_filters_by_relation(db: Path) -> None:
    add_fact(relation="role", object="data engineer", db_path=db)
    add_fact(relation="project", object="dbt redesign", db_path=db)
    add_fact(relation="curiosity", object="LLM evals", db_path=db)

    assert len(list_facts(db_path=db)) == 3
    assert len(list_facts(relations=["role"], db_path=db)) == 1
    assert len(list_facts(relations=["role", "project"], db_path=db)) == 2


def test_get_facts_by_ids_preserves_order(db: Path) -> None:
    id_a = add_fact(relation="role", object="A", db_path=db)
    id_b = add_fact(relation="role", object="B", db_path=db)
    id_c = add_fact(relation="role", object="C", db_path=db)

    rows = get_facts_by_ids([id_c, id_a, id_b], db_path=db)
    assert [r.object for r in rows] == ["C", "A", "B"]


def test_get_facts_by_ids_skips_missing(db: Path) -> None:
    id_a = add_fact(relation="role", object="A", db_path=db)
    rows = get_facts_by_ids([id_a, 99999], db_path=db)
    assert len(rows) == 1
    assert rows[0].object == "A"


def test_facts_tables_created(db: Path) -> None:
    """facts, facts_history tables + partial unique index exist after first call."""
    import sqlite3

    # Trigger initialisation via any user_store call
    add_fact(relation="role", object="x", db_path=db)

    conn = sqlite3.connect(db)
    try:
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('facts', 'facts_history')"
        )
        tables = {row[0] for row in cursor.fetchall()}

        cursor = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND name='uq_facts_current'"
        )
        index_row = cursor.fetchone()
    finally:
        conn.close()

    assert tables == {"facts", "facts_history"}
    assert index_row is not None, "uq_facts_current partial index should exist"
    assert (
        "valid_to IS NULL" in index_row[0]
    ), "uq_facts_current should be a partial index WHERE valid_to IS NULL"


# ── Profile Card (profile_attrs) ────────────────────────────────────────────


def test_profile_attrs_schema(db: Path) -> None:
    """profile_attrs table + partial unique index on (user_subject, attribute)
    WHERE valid_to IS NULL — many closed-out rows per attribute allowed."""
    import sqlite3

    # Trigger initialisation
    apply_profile_diff({}, source_fact_ids=[], generator_version="v1.0", db_path=db)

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
    assert get_profile_card(db_path=db) == {}


def test_get_profile_card_excludes_closed_rows(db: Path) -> None:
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


# ── is_profile_stale ────────────────────────────────────────────────────────
#
# Background: the frontend container has no LLM stack, so the daemon-thread
# regen fired from user_store.add_fact silently fails on UI writes. The
# fix is a session-start re-check in the agent (which DOES have the LLM
# stack): if facts have changed since the last profile_attrs regen, fire
# regeneration fresh. is_profile_stale is the cheap predicate that gates it.


def test_is_profile_stale_no_facts(db: Path) -> None:
    """No facts, no profile_attrs → not stale (nothing to regenerate)."""
    assert is_profile_stale(db_path=db) is False


def test_is_profile_stale_facts_no_profile(db: Path) -> None:
    """Facts exist, profile_attrs empty → stale (UI added facts, no regen ran)."""
    add_fact("role", "data scientist", db_path=db)
    assert is_profile_stale(db_path=db) is True


def test_is_profile_stale_fact_newer_than_profile(db: Path) -> None:
    """Fact added after the last regen → stale."""
    import time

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

    add_fact("role", "data scientist", db_path=db)
    time.sleep(1.1)
    apply_profile_diff(
        {"role": "data scientist"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )

    assert is_profile_stale(db_path=db) is False


def test_user_store_module_import_smoke() -> None:
    """Guard against accidental re-export drift — `user_store` is the canonical home
    for facts + profile_attrs. Importing the symbols directly here lets a future
    re-export shim from `session_store` slip past unnoticed if this assertion is
    ever weakened."""
    from knowledge import user_store

    assert hasattr(user_store, "add_fact")
    assert hasattr(user_store, "get_profile_card")
    assert hasattr(user_store, "FactRow")
