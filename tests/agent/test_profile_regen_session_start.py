# tests/agent/test_profile_regen_session_start.py
#
# Session-start hook that re-runs Profile Card regen if facts have changed
# since the last profile_attrs row. Closes the loop for UI-written facts
# (the frontend container has no LLM stack, so its data-layer regen hook
# silently no-ops; the agent picks up the slack at next session start).

from pathlib import Path

import pytest


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    return tmp_path / "test_sessions.db"


def test_schedule_regen_if_stale_fires_when_facts_newer(db: Path, monkeypatch) -> None:
    from agent.agent import _schedule_regen_if_stale
    from knowledge import profile_processor, session_store

    session_store.add_fact("role", "data scientist", db_path=db)

    calls: list[Path] = []
    monkeypatch.setattr(
        profile_processor, "schedule_regeneration", lambda p=None: calls.append(p)
    )

    _schedule_regen_if_stale(db_path=db)

    assert calls == [db]


def test_schedule_regen_if_stale_skips_when_fresh(db: Path, monkeypatch) -> None:
    """profile_attrs newer than facts → don't fire regen.

    Avoids paying LLM cost on every session start when nothing has changed
    since the last regen (most sessions, in steady state).
    """
    import time

    from agent.agent import _schedule_regen_if_stale
    from knowledge import profile_processor, session_store

    session_store.add_fact("role", "data scientist", db_path=db)
    time.sleep(1.1)
    session_store.apply_profile_diff(
        {"role": "data scientist"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )

    calls: list[Path] = []
    monkeypatch.setattr(
        profile_processor, "schedule_regeneration", lambda p=None: calls.append(p)
    )

    _schedule_regen_if_stale(db_path=db)

    assert calls == []


def test_schedule_regen_if_stale_skips_when_no_facts(db: Path, monkeypatch) -> None:
    """No facts at all → don't fire regen (nothing to regenerate against)."""
    from agent.agent import _schedule_regen_if_stale
    from knowledge import profile_processor

    calls: list[Path] = []
    monkeypatch.setattr(
        profile_processor, "schedule_regeneration", lambda p=None: calls.append(p)
    )

    _schedule_regen_if_stale(db_path=db)

    assert calls == []
