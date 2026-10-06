"""Click-to-copy for ids and URLs in the frontend (`ui_helpers.copyable`).

`ui.clipboard.write` is fire-and-forget JavaScript, which NiceGUI's user
simulation cannot answer (its `javascript_rules` only resolve awaited calls),
so the tests replace it at the framework boundary and record what was written.
"""

import pytest

from nicegui import ui
from nicegui.testing.user_simulation import user_simulation


@pytest.fixture
def clipboard(monkeypatch) -> list[str]:
    written: list[str] = []
    monkeypatch.setattr(ui.clipboard, "write", written.append)
    return written


async def test_click_copies_given_text_and_confirms(clipboard):
    """The element shows a short label but clicking copies the full text passed
    to `copyable`, then a toast names what was copied."""
    from frontend.ui_helpers import copyable

    def root() -> None:
        copyable(ui.label("Sep 02 — 860ae6"), "sess-2026-09-02-860ae6ff", "Session ID")

    async with user_simulation(root) as user:
        await user.open("/")
        user.find("Sep 02 — 860ae6").click()
        await user.should_see("Session ID copied")

    assert clipboard == ["sess-2026-09-02-860ae6ff"]


def _brief():
    from datetime import UTC, datetime
    from pathlib import Path

    from core.briefs import BriefRow

    return BriefRow(
        brief_id="b1",
        slug="s",
        title="T",
        status="drafted",
        question="Q?",
        content_ids=["kp_queue::377d130d"],
        opening_moves=None,
        related_artifacts=None,
        drafted_at=datetime(2026, 9, 2, tzinfo=UTC),
        body="B",
        path=Path("b1_s.md"),
    )


async def test_brief_ref_shows_url_and_id_chips_that_copy(clipboard):
    from frontend.briefs_panel import _render_read_mode

    def root() -> None:
        _render_read_mode(
            _brief(),
            ref_urls={"kp_queue::377d130d": "https://example.com/a"},
            on_enter_edit=lambda: None,
            on_status_change=lambda _s: None,
        )

    async with user_simulation(root) as user:
        await user.open("/")
        user.find("https://example.com/a").click()
        await user.should_see("URL copied")
        user.find("kp_queue::377d130d").click()
        await user.should_see("Content ID copied")

    assert clipboard == ["https://example.com/a", "kp_queue::377d130d"]


async def test_briefs_panel_resolves_ref_urls_from_the_corpus(monkeypatch):
    """Briefs store content ids but no URLs; selecting one looks them up."""
    from frontend import data
    from frontend.briefs_panel import build_briefs_panel

    brief = _brief()

    async def _list_briefs(**_kw):
        return [brief]

    async def _read_brief(_brief_id):
        return brief

    async def _urls_for_content_ids(ids):
        return {"kp_queue::377d130d": "https://example.com/a"}

    monkeypatch.setattr(data, "list_briefs", _list_briefs)
    monkeypatch.setattr(data, "read_brief", _read_brief)
    monkeypatch.setattr(
        data, "urls_for_content_ids", _urls_for_content_ids, raising=False
    )

    async def root() -> None:
        await build_briefs_panel().reload()

    async with user_simulation(root) as user:
        await user.open("/")
        user.find(ui.card).click()
        await user.should_see("https://example.com/a")


def _note(url: str = "https://example.com/a"):
    from datetime import date

    from core.notes import NoteRow

    return NoteRow(
        note_id="2026-09-02_t-abc123",
        date=date(2026, 9, 2),
        title="T",
        source="Medium",
        url=url,
        body="Body.",
    )


async def test_note_detail_shows_and_copies_both_url_and_content_id(clipboard):
    from frontend.notes_panel import _render_note_detail

    async def _noop() -> None:
        return None

    def root() -> None:
        _render_note_detail(
            _note(),
            content_id="kp_queue::377d130d",
            refresh_detail=_noop,
            reload_list=_noop,
        )

    async with user_simulation(root) as user:
        await user.open("/")
        user.find("https://example.com/a").click()
        await user.should_see("URL copied")
        user.find("kp_queue::377d130d").click()
        await user.should_see("Content ID copied")

    assert clipboard == ["https://example.com/a", "kp_queue::377d130d"]


async def test_notes_panel_resolves_the_content_id_from_the_note_url(monkeypatch):
    """Notes store a URL but no content id; selecting one looks the id up."""
    from frontend import data
    from frontend.notes_panel import build_notes_panel

    note = _note("https://example.com/a")

    async def _list_notes():
        return [note]

    async def _read_note(_note_id):
        return note

    async def _content_id_for_url(url):
        return {"https://example.com/a": "kp_queue::377d130d"}.get(url)

    monkeypatch.setattr(data, "list_notes", _list_notes)
    monkeypatch.setattr(data, "read_note", _read_note)
    monkeypatch.setattr(data, "content_id_for_url", _content_id_for_url, raising=False)

    async def root() -> None:
        await build_notes_panel().reload()

    async with user_simulation(root) as user:
        await user.open("/")
        user.find(ui.card).click()
        await user.should_see("kp_queue::377d130d")


async def test_note_still_opens_when_the_content_id_lookup_fails(monkeypatch):
    """The id chip is optional; a corpus error must not stop the note opening."""
    import sqlite3

    from frontend import data
    from frontend.notes_panel import build_notes_panel
    from knowledge import store

    note = _note("https://example.com/a")

    async def _list_notes():
        return [note]

    async def _read_note(_note_id):
        return note

    def _locked(*_a, **_kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(data, "list_notes", _list_notes)
    monkeypatch.setattr(data, "read_note", _read_note)
    monkeypatch.setattr(store, "get_content_by_url", _locked)

    async def root() -> None:
        await build_notes_panel().reload()

    async with user_simulation(root) as user:
        await user.open("/")
        user.find(ui.card).click()
        await user.should_see("Body.")


async def test_brief_still_opens_when_the_ref_url_lookup_fails(monkeypatch):
    """The URL chips are optional; a corpus error must not stop the brief opening."""
    import sqlite3

    from frontend import data
    from frontend.briefs_panel import build_briefs_panel
    from knowledge import store

    brief = _brief()

    async def _list_briefs(**_kw):
        return [brief]

    async def _read_brief(_brief_id):
        return brief

    def _locked(*_a, **_kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(data, "list_briefs", _list_briefs)
    monkeypatch.setattr(data, "read_brief", _read_brief)
    monkeypatch.setattr(store, "get_content_by_id", _locked)

    async def root() -> None:
        await build_briefs_panel().reload()

    async with user_simulation(root) as user:
        await user.open("/")
        user.find(ui.card).click()
        await user.should_see("kp_queue::377d130d")
