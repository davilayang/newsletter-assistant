"""Panel-handler wiring for the notes-tab promote toggle (NA-2)."""

from unittest.mock import AsyncMock, MagicMock

import core.notes as _notes
import pytest


@pytest.mark.asyncio
async def test_toggle_promote_flips_file_calls_refresh_and_positive_notify(
    tmp_path, monkeypatch
):
    """Promoting a note (false → true): writes the flip, refreshes detail +
    list, fires positive notify. No Undo action on promote."""
    from frontend.notes_panel import _toggle_promote

    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _notes.save_note(
        "Body.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        notes_dir=tmp_path,
    )
    row = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert row is not None and row.promote is False

    refresh_detail = AsyncMock()
    reload_list = AsyncMock()
    notify = MagicMock()

    await _toggle_promote(
        row,
        refresh_detail=refresh_detail,
        reload_list=reload_list,
        notify=notify,
    )

    after = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert after is not None
    assert after.promote is True

    refresh_detail.assert_awaited_once()
    reload_list.assert_awaited_once()
    (msg,), kwargs = notify.call_args
    assert msg == "Promoted to wiki"
    assert kwargs.get("type") == "positive"
    assert "actions" not in kwargs


@pytest.mark.asyncio
async def test_toggle_promote_unpromote_fires_warning_with_undo_action(
    tmp_path, monkeypatch
):
    """Un-promoting (true → false): writes the flip, refreshes, fires warning
    notify carrying an Undo action scoped to a 6s window."""
    from frontend.notes_panel import _toggle_promote

    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _notes.save_note(
        "Body.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        notes_dir=tmp_path,
    )
    _notes.set_note_promote(path.stem, True, notes_dir=tmp_path)
    row = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert row is not None and row.promote is True

    refresh_detail = AsyncMock()
    reload_list = AsyncMock()
    notify = MagicMock()

    await _toggle_promote(
        row,
        refresh_detail=refresh_detail,
        reload_list=reload_list,
        notify=notify,
    )

    after = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert after is not None
    assert after.promote is False

    refresh_detail.assert_awaited_once()
    reload_list.assert_awaited_once()
    (msg,), kwargs = notify.call_args
    assert msg == "Un-promoted"
    assert kwargs.get("type") == "warning"
    assert kwargs.get("timeout") == 6000
    actions = kwargs.get("actions")
    assert isinstance(actions, list) and len(actions) == 1
    assert actions[0]["label"] == "Undo"
    assert callable(actions[0]["handler"])


@pytest.mark.asyncio
async def test_toggle_promote_missing_note_notifies_negative_and_skips_refresh(
    tmp_path, monkeypatch
):
    """If the file vanished between render and click, no crash — negative
    notify + skipped refresh (nothing to refresh to)."""
    from datetime import date

    from core.notes import NoteRow
    from frontend.notes_panel import _toggle_promote

    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    ghost = NoteRow(
        note_id="2026-07-09_ghost-abcdef",
        date=date(2026, 7, 9),
        title="Ghost",
        source="Medium",
        url="",
        body="",
    )
    refresh_detail = AsyncMock()
    reload_list = AsyncMock()
    notify = MagicMock()

    await _toggle_promote(
        ghost,
        refresh_detail=refresh_detail,
        reload_list=reload_list,
        notify=notify,
    )

    refresh_detail.assert_not_awaited()
    reload_list.assert_not_awaited()
    (msg,), kwargs = notify.call_args
    assert "not found" in msg.lower()
    assert kwargs.get("type") == "negative"


import pytest


@pytest.mark.parametrize(
    "url,expected",
    [
        ("", False),
        ("https://knowledge-queue.example/kp_queue::abc", False),
        ("https://foo.test/x", False),
        ("http://something.invalid", False),
        ("http://localhost.localhost/", False),
        ("https://medium.com/p/123", True),
        ("https://real.example.com/foo", True),
        ("https://www.example.com", True),
    ],
)
def test_is_real_url(url, expected):
    from frontend.notes_panel import _is_real_url

    assert _is_real_url(url) is expected
