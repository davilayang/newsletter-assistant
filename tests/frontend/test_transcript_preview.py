"""A paused session's transcript is previewed dimmed until the user chooses.

Resuming that session keeps the transcript and un-dims it; any other session
connecting (New session, or Connect after the offer expired) clears it first.
"""

from nicegui import ui
from nicegui.testing.user_simulation import user_simulation

ROOM = "newsletter-a184df0f1562"
TURNS = [("assistant", "Khalil says emotions carry useful detail.", "07:38")]


async def _with_preview(check) -> None:
    from frontend.ui_helpers import TranscriptPreview

    state: dict = {}

    def root() -> None:
        state["box"] = ui.column()
        state["preview"] = TranscriptPreview(state["box"])

    async with user_simulation(root) as user:
        await user.open("/")
        await check(user, state["box"], state["preview"])


async def test_preview_shows_the_paused_transcript_dimmed():
    async def check(user, box, preview):
        preview.begin(ROOM)
        preview.show(ROOM, TURNS)
        await user.should_see("Khalil says emotions carry useful detail.")
        assert "transcript-preview" in box.classes

    await _with_preview(check)


async def test_resuming_that_session_keeps_the_transcript_and_undims_it():
    async def check(user, box, preview):
        preview.begin(ROOM)
        preview.show(ROOM, TURNS)
        preview.on_connected(ROOM)
        await user.should_see("Khalil says emotions carry useful detail.")
        assert "transcript-preview" not in box.classes

    await _with_preview(check)


async def test_another_session_connecting_clears_the_preview():
    async def check(user, box, preview):
        preview.begin(ROOM)
        preview.show(ROOM, TURNS)
        preview.on_connected("newsletter-fresh0000000")
        await user.should_not_see("Khalil says emotions carry useful detail.")
        assert "transcript-preview" not in box.classes

    await _with_preview(check)


async def test_a_preview_arriving_after_a_session_connected_is_discarded():
    from frontend.ui_helpers import add_chat_message

    async def check(user, box, preview):
        preview.begin(ROOM)  # the transcript read is still in flight
        preview.on_connected("newsletter-fresh0000000")
        add_chat_message("assistant", "Good morning.", "07:51", container=box)
        preview.show(ROOM, TURNS)  # the read finishes late
        await user.should_see("Good morning.")
        await user.should_not_see("Khalil says emotions carry useful detail.")
        assert "transcript-preview" not in box.classes

    await _with_preview(check)


async def test_resuming_before_the_read_lands_still_shows_that_history_first():
    from frontend.ui_helpers import add_chat_message

    async def check(user, box, preview):
        preview.begin(ROOM)  # the transcript read is still in flight
        preview.on_connected(ROOM)  # Resume connected to the same session
        add_chat_message("user", "Carry on.", "07:51", container=box)
        preview.show(ROOM, TURNS)  # the read finishes late
        await user.should_see("Khalil says emotions carry useful detail.")
        await user.should_see("Carry on.")
        assert "transcript-preview" not in box.classes
        texts = [el.content for el in box.descendants() if isinstance(el, ui.html)]
        assert texts == ["Khalil says emotions carry useful detail.", "Carry on."]

    await _with_preview(check)
