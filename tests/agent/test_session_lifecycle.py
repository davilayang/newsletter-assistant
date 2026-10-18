"""Agent-side session lifecycle: startup cancellation and the user leaving.

`session(ctx)` runs against a mocked JobContext with every model and store
stubbed; room event handlers are captured so tests can fire them.

LiveKit cancels the entrypoint when its room goes away and then runs the
shutdown callbacks registered so far, so the callback that stamps `ended_at`
and spawns the summary must be registered before `AgentSession.start()`.

When the user's page leaves the room, the agent records when and who in the
room metadata, so another tab can find the paused session and rejoin it with
the same identity.
"""

import asyncio
import json

from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

ROOM = "newsletter-startup0001"


def _ctx() -> tuple[MagicMock, dict]:
    ctx = MagicMock()
    ctx.room.name = ROOM
    ctx.api.room.update_room_metadata = AsyncMock()
    handlers: dict = {}

    def on(event):
        def register(fn):
            handlers[event] = fn
            return fn

        return register

    ctx.room.on = on
    return ctx, handlers


@contextmanager
def _patched_session(agent_session: MagicMock):
    from agent import agent as agent_mod

    with (
        patch.object(agent_mod, "session_store") as store,
        patch.object(agent_mod, "tracing"),
        patch.object(agent_mod, "_schedule_regen_if_stale"),
        patch.object(agent_mod, "start_user_context"),
        patch.object(agent_mod, "build_chat_context"),
        patch.object(agent_mod, "build_agent_llm"),
        patch.object(agent_mod, "build_agent_stt"),
        patch.object(agent_mod, "build_agent_tts"),
        patch.object(agent_mod, "MultilingualModel"),
        patch.object(agent_mod, "NewsletterAssistant"),
        patch.object(agent_mod, "_greet", AsyncMock()),
        patch.object(agent_mod, "AgentSession", return_value=agent_session),
        patch.object(agent_mod, "end_session_and_summarize") as ended,
    ):
        store.get_session_turns.return_value = []
        yield agent_mod, ended


@pytest.mark.asyncio
async def test_room_deleted_during_startup_still_ends_the_session():
    ctx, _ = _ctx()
    agent_session = MagicMock()
    agent_session.start = AsyncMock(side_effect=asyncio.CancelledError)

    with _patched_session(agent_session) as (agent_mod, ended):
        with pytest.raises(asyncio.CancelledError):
            await agent_mod.session(ctx)

        for call in ctx.add_shutdown_callback.call_args_list:
            await call.args[0]()

    assert [c.args[0] for c in ended.call_args_list] == [ROOM]


@pytest.mark.asyncio
async def test_user_leaving_records_when_and_who_in_room_metadata():
    ctx, handlers = _ctx()
    agent_session = MagicMock()
    agent_session.start = AsyncMock()
    user = MagicMock()
    user.identity = "user-43c9c244"

    with _patched_session(agent_session) as (agent_mod, _):
        await agent_mod.session(ctx)
        before = datetime.now(UTC)
        handlers["participant_disconnected"](user)
        await asyncio.sleep(0.01)

    (call,) = ctx.api.room.update_room_metadata.await_args_list
    req = call.args[0]
    meta = json.loads(req.metadata)
    assert req.room == ROOM
    assert meta["left_identity"] == "user-43c9c244"
    assert datetime.fromisoformat(meta["left_at"]) >= before.replace(microsecond=0)


@pytest.mark.asyncio
async def test_user_rejoining_clears_the_left_mark_after_any_write_in_flight():
    ctx, handlers = _ctx()
    agent_session = MagicMock()
    agent_session.start = AsyncMock()
    user = MagicMock()
    user.identity = "user-43c9c244"
    landed: list[str] = []
    first_write = asyncio.Event()

    async def update(req):
        if not landed and req.metadata:
            await first_write.wait()  # the "left" write is slow to reach LiveKit
        landed.append(req.metadata)

    ctx.api.room.update_room_metadata = update

    with _patched_session(agent_session) as (agent_mod, _):
        await agent_mod.session(ctx)
        handlers["participant_disconnected"](user)
        handlers["participant_connected"](user)
        await asyncio.sleep(0.01)
        first_write.set()
        await asyncio.sleep(0.01)

    assert [bool(m) for m in landed] == [True, False]
