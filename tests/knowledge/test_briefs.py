# tests/knowledge/test_briefs.py
"""knowledge.briefs — brief lifecycle store backed by data/briefs.db."""

import sqlite3

from pathlib import Path
from uuid import uuid4

import pytest

from knowledge.briefs import (
    briefs_by_content,
    get_brief,
    save_brief,
    update_brief_status,
)
from knowledge.briefs.state_machine import (
    InvalidTransitionError,
    validate_transition,
)


def _new_brief(db: Path, **overrides) -> str:
    bid = str(uuid4())
    payload = dict(
        brief_id=bid,
        title="Vincent Chen eval",
        slug=f"vincent-chen-eval-{bid[:8]}",
        body="# Brief\nDo the thing.",
        question="How does Vincent Chen frame eval?",
        content_ids=["c1", "c2"],
        target_path=None,
        citations=None,
        opening_moves=["Read packages/mcp/README.md"],
        related_artifacts=None,
        db_path=db,
    )
    payload.update(overrides)
    save_brief(**payload)
    return bid


def test_save_brief_then_get_returns_row(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    row = get_brief(bid, db_path=db)
    assert row is not None
    assert row.brief_id == bid
    assert row.title == "Vincent Chen eval"
    assert row.slug.startswith("vincent-chen-eval-")
    assert row.body == "# Brief\nDo the thing."
    assert row.question == "How does Vincent Chen frame eval?"
    assert row.content_ids == ["c1", "c2"]
    assert row.opening_moves == ["Read packages/mcp/README.md"]
    assert row.status == "published"
    assert row.drafted_at.tzinfo is not None
    assert row.published_at is not None
    assert row.claimed_at is None
    assert row.executed_at is None
    assert row.superseded_by is None
    assert row.abandoned_reason is None


def test_get_brief_unknown_id_returns_none(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    assert get_brief(str(uuid4()), db_path=db) is None


def test_save_brief_populates_brief_content_links(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db, content_ids=["a", "b", "c"])
    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT content_id FROM brief_content_links WHERE brief_id = ? "
        "ORDER BY content_id",
        (bid,),
    ).fetchall()
    conn.close()
    assert [r[0] for r in rows] == ["a", "b", "c"]


def test_briefs_by_content_returns_briefs_referencing_content(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid_x = _new_brief(db, content_ids=["x", "y"])
    bid_y = _new_brief(db, content_ids=["y", "z"])
    bid_z = _new_brief(db, content_ids=["z"])
    found = {b.brief_id for b in briefs_by_content("y", db_path=db)}
    assert found == {bid_x, bid_y}
    assert bid_z not in found


def test_save_brief_rejects_content_ids_over_25(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    too_many = [f"c{i}" for i in range(26)]
    with pytest.raises(sqlite3.IntegrityError):
        _new_brief(db, content_ids=too_many)


# ── State machine ────────────────────────────────────────────────────────────


class TestValidateTransition:
    @pytest.mark.parametrize(
        "src,dst",
        [
            ("published", "claimed"),
            ("published", "abandoned"),
            ("published", "superseded"),
            ("claimed", "executed"),
            ("claimed", "abandoned"),
        ],
    )
    def test_valid_transitions(self, src: str, dst: str) -> None:
        validate_transition(src, dst)  # does not raise

    @pytest.mark.parametrize(
        "src,dst",
        [
            ("published", "executed"),  # must claim first
            ("published", "published"),  # no-op
            ("executed", "claimed"),  # executed is terminal
            ("executed", "executed"),
            ("abandoned", "claimed"),  # abandoned is terminal
            ("superseded", "claimed"),  # superseded is terminal
            ("claimed", "published"),  # no rewind
            ("claimed", "superseded"),  # supersede only from published
        ],
    )
    def test_invalid_transitions(self, src: str, dst: str) -> None:
        with pytest.raises(InvalidTransitionError):
            validate_transition(src, dst)


# ── update_brief_status ──────────────────────────────────────────────────────


def test_update_brief_status_published_to_claimed_sets_timestamp(
    tmp_path: Path,
) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    update_brief_status(bid, "claimed", claimed_by="laptop-A", db_path=db)
    row = get_brief(bid, db_path=db)
    assert row is not None
    assert row.status == "claimed"
    assert row.claimed_at is not None
    assert row.claimed_by == "laptop-A"


def test_update_brief_status_claimed_requires_claimed_by(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    with pytest.raises(ValueError, match="claimed_by"):
        update_brief_status(bid, "claimed", db_path=db)


def test_update_brief_status_executed_requires_run_summary(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    update_brief_status(bid, "claimed", claimed_by="laptop-A", db_path=db)
    with pytest.raises(ValueError, match="run_summary"):
        update_brief_status(bid, "executed", db_path=db)


def test_update_brief_status_executed_records_executed_at(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    update_brief_status(bid, "claimed", claimed_by="laptop-A", db_path=db)
    update_brief_status(bid, "executed", run_summary="shipped PR", db_path=db)
    row = get_brief(bid, db_path=db)
    assert row is not None
    assert row.status == "executed"
    assert row.executed_at is not None


def test_update_brief_status_abandoned_requires_reason(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    with pytest.raises(ValueError, match="abandoned_reason"):
        update_brief_status(bid, "abandoned", db_path=db)


def test_update_brief_status_abandoned_persists_reason(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    update_brief_status(bid, "abandoned", abandoned_reason="rabbit hole", db_path=db)
    row = get_brief(bid, db_path=db)
    assert row is not None
    assert row.status == "abandoned"
    assert row.abandoned_reason == "rabbit hole"


def test_update_brief_status_superseded_requires_link(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    with pytest.raises(ValueError, match="superseded_by"):
        update_brief_status(bid, "superseded", db_path=db)


def test_update_brief_status_superseded_persists_link(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    new_bid = _new_brief(db)
    update_brief_status(bid, "superseded", superseded_by=new_bid, db_path=db)
    row = get_brief(bid, db_path=db)
    assert row is not None
    assert row.status == "superseded"
    assert row.superseded_by == new_bid


def test_update_brief_status_rejects_invalid_transition(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    with pytest.raises(InvalidTransitionError):
        update_brief_status(bid, "executed", run_summary="x", db_path=db)


def test_update_brief_status_terminal_state_locks(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    update_brief_status(bid, "claimed", claimed_by="laptop-A", db_path=db)
    update_brief_status(bid, "executed", run_summary="done", db_path=db)
    with pytest.raises(InvalidTransitionError):
        update_brief_status(bid, "abandoned", abandoned_reason="too late", db_path=db)


def test_update_brief_status_unknown_brief_raises(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    with pytest.raises(LookupError):
        update_brief_status(str(uuid4()), "claimed", claimed_by="x", db_path=db)


def test_save_brief_rejects_claimed_by_over_128_via_update(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _new_brief(db)
    too_long = "x" * 129
    with pytest.raises(sqlite3.IntegrityError):
        update_brief_status(bid, "claimed", claimed_by=too_long, db_path=db)
