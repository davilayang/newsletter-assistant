# tests/knowledge/test_briefs_runs.py
"""brief_runs + brief_run_events — consumption ledger + SLA monitoring."""

import sqlite3

from pathlib import Path
from uuid import uuid4

import pytest

from knowledge.briefs import (
    get_brief_run,
    record_brief_run_event,
    save_brief,
    start_brief_run,
)


def _seed_brief(db: Path) -> str:
    bid = str(uuid4())
    save_brief(
        brief_id=bid,
        title="seed",
        slug=f"seed-{bid[:8]}",
        body="body",
        question="q?",
        content_ids=["c1"],
        db_path=db,
    )
    return bid


def test_start_brief_run_returns_run_id(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    run_id = start_brief_run(bid, db_path=db)
    assert isinstance(run_id, str) and len(run_id) > 0


def test_start_brief_run_records_device_id(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    run_id = start_brief_run(bid, device_id="laptop-A", db_path=db)
    row = get_brief_run(run_id, db_path=db)
    assert row["device_id"] == "laptop-A"
    assert row["brief_id"] == bid
    assert row["run_status"] == "in_progress"
    assert row["started_at"] is not None
    assert row["ended_at"] is None
    assert row["last_event_at"] is None
    assert row["events"] == []


def test_start_brief_run_unknown_brief_raises(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    with pytest.raises(LookupError):
        start_brief_run(str(uuid4()), db_path=db)


def test_record_brief_run_event_appends(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    run_id = start_brief_run(bid, db_path=db)
    record_brief_run_event(
        run_id,
        event_type="brief_loaded",
        refs=[f"brief://{bid}"],
        summary="loaded",
        db_path=db,
    )
    record_brief_run_event(
        run_id,
        event_type="raw_loaded",
        refs=["c1"],
        db_path=db,
    )
    row = get_brief_run(run_id, db_path=db)
    assert [e["event_type"] for e in row["events"]] == [
        "brief_loaded",
        "raw_loaded",
    ]
    assert row["events"][0]["refs"] == [f"brief://{bid}"]
    assert row["events"][1]["refs"] == ["c1"]


def test_record_brief_run_event_updates_last_event_at(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    run_id = start_brief_run(bid, db_path=db)
    record_brief_run_event(run_id, event_type="brief_loaded", db_path=db)
    row1 = get_brief_run(run_id, db_path=db)
    assert row1["last_event_at"] is not None

    # Second event must move last_event_at forward (or at least not backward).
    record_brief_run_event(run_id, event_type="raw_loaded", db_path=db)
    row2 = get_brief_run(run_id, db_path=db)
    assert row2["last_event_at"] >= row1["last_event_at"]


def test_record_brief_run_event_unknown_run_rejects(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    _ = bid
    with pytest.raises((sqlite3.IntegrityError, LookupError)):
        record_brief_run_event(str(uuid4()), event_type="brief_loaded", db_path=db)


def test_get_brief_run_unknown_returns_none(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    assert get_brief_run(str(uuid4()), db_path=db) is None
