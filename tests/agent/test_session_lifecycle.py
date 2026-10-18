"""A room deleted while the agent is still starting must still end the session.

LiveKit cancels the entrypoint when its room goes away and then runs the
shutdown callbacks registered so far. The callback that stamps `ended_at` and
spawns the summary has to be registered before `AgentSession.start()`, or a
room closed during startup leaves the session open with no summary.
"""

import asyncio

from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_room_deleted_during_startup_still_ends_the_session():
    from agent import agent as agent_mod

    ctx = MagicMock()
    ctx.room.name = "newsletter-startup0001"
    agent_session = MagicMock()
    agent_session.start = AsyncMock(side_effect=asyncio.CancelledError)
    ended: list[str] = []

    with (
        patch.object(agent_mod, "session_store"),
        patch.object(agent_mod, "tracing"),
        patch.object(agent_mod, "_schedule_regen_if_stale"),
        patch.object(agent_mod, "start_user_context"),
        patch.object(agent_mod, "build_chat_context"),
        patch.object(agent_mod, "build_agent_llm"),
        patch.object(agent_mod, "build_agent_stt"),
        patch.object(agent_mod, "build_agent_tts"),
        patch.object(agent_mod, "MultilingualModel"),
        patch.object(agent_mod, "NewsletterAssistant"),
        patch.object(agent_mod, "AgentSession", return_value=agent_session),
        patch.object(agent_mod, "end_session_and_summarize", side_effect=ended.append),
    ):
        agent_mod.session_store.get_session_turns.return_value = []
        with pytest.raises(asyncio.CancelledError):
            await agent_mod.session(ctx)

        for call in ctx.add_shutdown_callback.call_args_list:
            await call.args[0]()

    assert ended == ["newsletter-startup0001"]
