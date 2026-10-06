"""Click-to-copy for ids shown in frontend popups (`ui_helpers.copyable`).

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


async def test_without_text_copies_what_the_element_shows_at_click_time(clipboard):
    """A reused dialog sets its id label per item; the copy must follow the
    label's current text, not the text it had when `copyable` was applied."""
    from frontend.ui_helpers import copyable

    def root() -> None:
        lbl = copyable(ui.label("placeholder"), what="Content ID")
        lbl.set_text("kp_queue::374d130d")

    async with user_simulation(root) as user:
        await user.open("/")
        user.find("kp_queue::374d130d").click()
        await user.should_see("Content ID copied")

    assert clipboard == ["kp_queue::374d130d"]


async def test_brief_ref_chip_copies_its_content_id(clipboard):
    from datetime import UTC, datetime
    from pathlib import Path

    from core.briefs import BriefRow
    from frontend.briefs_panel import _render_read_mode

    brief = BriefRow(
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

    def root() -> None:
        _render_read_mode(
            brief, on_enter_edit=lambda: None, on_status_change=lambda _s: None
        )

    async with user_simulation(root) as user:
        await user.open("/")
        user.find("kp_queue::377d130d").click()
        await user.should_see("Content ID copied")

    assert clipboard == ["kp_queue::377d130d"]
