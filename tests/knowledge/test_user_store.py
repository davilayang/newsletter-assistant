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


# ── Profile Card (profile_attrs) ────────────────────────────────────────────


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
    """Guard against accidental re-export drift — facts + profile_attrs live in
    `user_store`, not `session_store`."""
    from knowledge import user_store

    assert hasattr(user_store, "add_fact")
    assert hasattr(user_store, "get_profile_card")
    assert hasattr(user_store, "FactRow")


def test_user_store_owns_its_own_db_file():
    """User-model tables live in data/user_model.db, not sessions.db (Phase 2 move)."""
    from core.config import settings
    from knowledge import session_store, user_store

    assert user_store.DB_PATH == settings.paths.user_model_db
    assert user_store.DB_PATH.name == "user_model.db"
    assert user_store.DB_PATH != session_store.DB_PATH


# ── context_pages: versioned user-context pages synced from Notion ───────────
#
# Every edition of a page is kept; the agent reads only the current one
# (valid_to IS NULL). An edition is (name, aliases, body); any word
# change writes a new version, whitespace-only reflow does not.

import sqlite3  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

_PAGE = "page-kos"
_EDITED = "2026-10-01T09:00:00.000Z"
_NEWER = "2026-10-02T09:00:00.000Z"


def _upsert(db: Path, **overrides):
    from knowledge.user_store import upsert_context_page

    fields = dict(
        name="Knowledge OS",
        aliases="kos, knowledge os",
        body_md="Voice agent plus pipeline.\n\nRecall has five lanes.",
        truncated=False,
        notion_edited_at=_EDITED,
    )
    fields.update(overrides)
    page_id = fields.pop("notion_page_id", _PAGE)
    return upsert_context_page(page_id, db_path=db, **fields)


def _all_rows(db: Path, page_id: str = _PAGE) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM context_pages WHERE notion_page_id = ? ORDER BY id",
            (page_id,),
        ).fetchall()
    finally:
        conn.close()


def test_first_upsert_creates_the_current_edition(db: Path) -> None:
    from knowledge.user_store import list_current_context_pages

    assert _upsert(db) == "created"

    [page] = list_current_context_pages(db_path=db)
    assert page.name == "Knowledge OS"
    assert page.aliases == "kos, knowledge os"
    assert "five lanes" in page.body_md


@pytest.mark.parametrize(
    "body",
    [
        "Voice agent plus pipeline.\n\nRecall has five lanes.",
        "Voice agent  plus\npipeline.\n\n\nRecall has five   lanes.",
    ],
)
def test_same_words_write_no_new_version(db: Path, body: str) -> None:
    _upsert(db)

    assert _upsert(db, body_md=body) == "unchanged"
    assert len(_all_rows(db)) == 1


@pytest.mark.parametrize(
    "reflow", [{"name": "Knowledge  OS"}, {"aliases": "kos,  knowledge\nos"}]
)
def test_whitespace_in_name_or_aliases_writes_no_new_version(
    db: Path, reflow: dict
) -> None:
    _upsert(db)

    assert _upsert(db, **reflow) == "unchanged"
    assert len(_all_rows(db)) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"body_md": "Voice agent plus pipeline.\n\nRecall has six lanes."},
        {"aliases": "kos, knowledge os, k-os"},
        {"name": "Knowledge-OS"},
    ],
)
def test_any_word_change_writes_a_new_version_and_keeps_the_old(
    db: Path, change: dict
) -> None:
    from knowledge.user_store import list_current_context_pages

    _upsert(db)

    assert _upsert(db, **change) == "new_version"

    rows = _all_rows(db)
    assert len(rows) == 2
    assert rows[0]["valid_to"] is not None
    assert rows[1]["valid_to"] is None
    assert rows[0]["name"] == "Knowledge OS"
    assert rows[0]["aliases"] == "kos, knowledge os"
    assert rows[0]["body_md"] == "Voice agent plus pipeline.\n\nRecall has five lanes."
    [current] = list_current_context_pages(db_path=db)
    for key, value in change.items():
        assert getattr(current, key) == value


def test_concurrent_upserts_of_the_same_edit_write_one_version(db: Path) -> None:
    # The race is timing-dependent, so it is run on five pages: a missing
    # write lock loses at least one of them on almost every run.
    for n in range(5):
        page = f"page-race-{n}"
        _upsert(db, notion_page_id=page)
        results: list[str] = []
        errors: list[BaseException] = []
        start = threading.Barrier(4, timeout=10)

        def worker(page: str = page) -> None:
            start.wait()
            try:
                results.append(
                    _upsert(db, notion_page_id=page, body_md="Recall has six lanes.")
                )
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert not any(t.is_alive() for t in threads), page

        assert errors == [], page
        assert sorted(results) == ["new_version"] + ["unchanged"] * 3, page
        assert len(_all_rows(db, page)) == 2, page


def test_closing_drops_unseen_pages_and_keeps_their_history(db: Path) -> None:
    from knowledge.user_store import (
        close_context_pages_except,
        list_current_context_pages,
    )

    _upsert(db)
    _upsert(db, notion_page_id="page-pricing", name="Pricing pipeline", aliases="")

    close_context_pages_except({"page-pricing"}, db_path=db)

    assert [p.name for p in list_current_context_pages(db_path=db)] == [
        "Pricing pipeline"
    ]
    [closed] = _all_rows(db)
    assert closed["valid_to"] is not None

    assert _upsert(db) == "new_version"
    assert len(_all_rows(db)) == 2
    assert {p.name for p in list_current_context_pages(db_path=db)} == {
        "Knowledge OS",
        "Pricing pipeline",
    }


def test_an_older_edition_arriving_late_is_stale_and_writes_nothing(
    db: Path,
) -> None:
    from knowledge.user_store import list_current_context_pages

    newer = "2026-10-02T09:00:00.000Z"
    _upsert(db, body_md="Recall has six lanes.", notion_edited_at=newer)
    before = [dict(r) for r in _all_rows(db)]

    # A slower sync that read Notion before the edit finishes last.
    assert _upsert(db, body_md="Recall has five lanes.") == "stale"

    assert [dict(r) for r in _all_rows(db)] == before
    [current] = list_current_context_pages(db_path=db)
    assert current.body_md == "Recall has six lanes."
    assert current.notion_edited_at == newer


def test_an_unchanged_upsert_moves_the_bookkeeping_forward(db: Path) -> None:
    from knowledge.user_store import list_current_context_pages

    _upsert(db)
    [before] = list_current_context_pages(db_path=db)
    later = "2026-10-02T09:00:00.000Z"
    time.sleep(0.01)  # synced_at is wall-clock; make "later" observable

    # Whitespace-only edit: same words, newer Notion timestamp.
    assert (
        _upsert(
            db,
            body_md="Voice agent plus pipeline.\nRecall has five lanes.",
            notion_edited_at=later,
        )
        == "unchanged"
    )

    rows = _all_rows(db)
    assert len(rows) == 1
    [after] = list_current_context_pages(db_path=db)
    assert after.notion_edited_at == later
    assert after.synced_at > before.synced_at
    assert after.body_md == before.body_md


def test_reactivating_with_an_edition_older_than_the_history_is_stale(
    db: Path,
) -> None:
    """A slow sync that read Notion before an edit, finishing after the page
    was closed, must not bring the older text back."""
    from knowledge.user_store import (
        close_context_pages_except,
        list_current_context_pages,
    )

    _upsert(db, body_md="Recall has six lanes.", notion_edited_at=_NEWER)
    close_context_pages_except(set(), db_path=db)
    before = [dict(r) for r in _all_rows(db)]

    assert _upsert(db, body_md="Recall has five lanes.") == "stale"

    assert [dict(r) for r in _all_rows(db)] == before
    assert list_current_context_pages(db_path=db) == []


def test_an_unchanged_upsert_refreshes_the_truncated_flag(db: Path) -> None:
    from knowledge.user_store import list_current_context_pages

    _upsert(db)
    assert _upsert(db, truncated=True, notion_edited_at=_NEWER) == "unchanged"

    [current] = list_current_context_pages(db_path=db)
    assert current.truncated is True
    assert len(_all_rows(db)) == 1


def test_context_page_writes_never_trigger_profile_regeneration(
    db: Path, monkeypatch
) -> None:
    from knowledge import profile_processor
    from knowledge.user_store import close_context_pages_except

    calls: list = []
    monkeypatch.setattr(
        profile_processor, "schedule_regeneration", lambda p=None: calls.append(p)
    )

    _upsert(db)  # created
    _upsert(db)  # unchanged
    _upsert(db, body_md="Recall has six lanes.")  # new_version
    _upsert(db, notion_edited_at="2026-09-01T09:00:00.000Z")  # stale
    close_context_pages_except(set(), db_path=db)  # closed
    _upsert(db)  # re-activated

    assert calls == []


def test_every_user_model_table_is_declared_in_the_dbml(tmp_path: Path) -> None:
    """`poe schema-check` skips a DB file that does not exist, so on CI it
    compares nothing. Build a fresh user_model.db from the shipped DDL and
    hold it to docs/schema/user_model.dbml here instead."""
    import re

    from knowledge.user_store import list_facts

    db = tmp_path / "user_model.db"
    list_facts(db_path=db)  # first connect applies the DDL
    conn = sqlite3.connect(db)
    try:
        live = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name NOT LIKE 'sqlite_%'"
            )
        }
    finally:
        conn.close()
    dbml = Path(__file__).parents[2] / "docs" / "schema" / "user_model.dbml"
    declared = set(re.findall(r"^Table\s+(\w+)", dbml.read_text(), re.M))

    assert live - declared == set()


def test_closing_with_a_cutoff_spares_pages_made_current_after_it(db: Path) -> None:
    from datetime import datetime, timezone

    from knowledge.user_store import (
        close_context_pages_except,
        list_current_context_pages,
    )

    _upsert(db, notion_page_id="page-a", name="A")
    _upsert(db, notion_page_id="page-b", name="B")
    time.sleep(0.01)
    cutoff = datetime.now(timezone.utc).isoformat()
    time.sleep(0.01)
    _upsert(db, notion_page_id="page-c", name="C")

    assert close_context_pages_except(set(), current_before=cutoff, db_path=db) == 2

    assert [p.name for p in list_current_context_pages(db_path=db)] == ["C"]
