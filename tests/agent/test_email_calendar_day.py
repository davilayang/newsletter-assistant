"""Gmail today/yesterday use calendar-day boundaries in the user's local
timezone, not rolling 24-hour windows."""

from datetime import datetime

import pytest

from agent.subscriptions.from_email import _build_query


def _fixed_now(monkeypatch, iso_with_tz: str) -> None:
    """Pin datetime.now() inside from_email to a fixed instant.

    Patches the module-level `datetime` symbol so the production call
    `datetime.now(_USER_TZ)` returns the frozen instant."""
    fixed = datetime.fromisoformat(iso_with_tz)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed

        @classmethod
        def strptime(cls, *args, **kwargs):  # delegate so ISO parsing still works
            return datetime.strptime(*args, **kwargs)

    monkeypatch.setattr("agent.subscriptions.from_email.datetime", _FrozenDatetime)


def test_today_is_calendar_day(monkeypatch) -> None:
    # Late-evening London — 23:30 local on 2026-05-15.
    _fixed_now(monkeypatch, "2026-05-15T23:30:00+01:00")
    q = _build_query("from:x", "today", topic=None)
    assert "after:2026/05/15" in q
    assert "before:2026/05/16" in q
    assert "newer_than:1d" not in q


def test_yesterday_is_previous_calendar_day(monkeypatch) -> None:
    _fixed_now(monkeypatch, "2026-05-15T23:30:00+01:00")
    q = _build_query("from:x", "yesterday", topic=None)
    assert "after:2026/05/14" in q
    assert "before:2026/05/15" in q
    assert "newer_than" not in q


def test_latest_is_unbounded() -> None:
    q = _build_query("from:x", "latest", topic=None)
    assert "after:" not in q
    assert "before:" not in q
    assert "newer_than" not in q


def test_iso_date_unchanged() -> None:
    q = _build_query("from:x", "2026-05-10", topic=None)
    assert "after:2026-05-10" in q
    assert "before:2026-05-11" in q


def test_iso_date_malformed_surfaces_user_message() -> None:
    """Malformed ISO dates still raise ValueError out of _build_query — caller
    surfaces it as the existing 'Date X not recognised...' message."""
    with pytest.raises(ValueError):
        _build_query("from:x", "2026-13-01", topic=None)
