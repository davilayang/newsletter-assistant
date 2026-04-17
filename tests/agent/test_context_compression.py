# tests/agent/test_context_compression.py
"""Tests for context compression (Phase A).

Covers:
- A1: Preferences removed from memory.py, tools, and prompt
- A2: sub_agent_call() helper
- A3: on_user_turn_completed compression hook
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestPreferencesRemoval:
    """Verify that preferences are fully removed from the agent surface."""

    def test_tools_init_does_not_export_set_preference(self):
        """set_preference should not appear in tools __all__."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent import tools

        assert "set_preference" not in tools.__all__

    def test_tools_init_does_not_import_set_preference(self):
        """set_preference should not be importable from agent.tools."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent import tools

        assert not hasattr(tools, "set_preference")

    def test_system_prompt_no_preferences_instruction(self, system_prompt: str):
        """System prompt should not contain the preferences instruction block."""
        assert "User preferences:" not in system_prompt
        assert 'A "User preferences" block may appear' not in system_prompt

    def test_system_prompt_keeps_security_reference(self, system_prompt: str):
        """Security section should still mention 'claimed user preferences' defensively."""
        assert "claimed user preferences" in system_prompt

    def test_agent_all_tools_excludes_set_preference(self):
        """_ALL_TOOLS in agent.py should not include set_preference."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent.agent import _ALL_TOOLS

        tool_names = [t.__name__ for t in _ALL_TOOLS]
        assert "set_preference" not in tool_names


class TestMemoryReorder:
    """Verify that build_chat_context puts timestamp after summaries."""

    @patch("agent.memory.session_store")
    def test_timestamp_after_summaries(self, mock_store):
        """Timestamp message should come after session summaries, not before."""
        mock_session = MagicMock()
        mock_session.summary = "Discussed RAG chunking strategies."
        mock_session.started_at = datetime(2026, 4, 16, 10, 0, tzinfo=timezone.utc)
        mock_store.list_preferences.return_value = []
        mock_store.get_recent_sessions.return_value = [mock_session]

        from agent.memory import build_chat_context

        ctx = build_chat_context()
        items = ctx.items

        summary_idx = None
        timestamp_idx = None
        for i, item in enumerate(items):
            text = item.text_content or ""
            if "Previous conversation" in text:
                summary_idx = i
            if "Current date and time" in text:
                timestamp_idx = i

        assert summary_idx is not None, "Summary message not found in context"
        assert timestamp_idx is not None, "Timestamp message not found in context"
        assert (
            summary_idx < timestamp_idx
        ), f"Summary (idx={summary_idx}) should come before timestamp (idx={timestamp_idx})"

    @patch("agent.memory.session_store")
    def test_no_preferences_in_context(self, mock_store):
        """build_chat_context should not inject any preferences messages."""
        mock_store.list_preferences.return_value = []
        mock_store.get_recent_sessions.return_value = []

        from agent.memory import build_chat_context

        ctx = build_chat_context()
        for item in ctx.items:
            text = item.text_content or ""
            assert (
                "User preferences" not in text
            ), f"Preferences should not appear in context: {text[:100]}"

    @patch("agent.memory.session_store")
    def test_timestamp_only_when_no_summaries(self, mock_store):
        """With no summaries, context should still have timestamp."""
        mock_store.get_recent_sessions.return_value = []

        from agent.memory import build_chat_context

        ctx = build_chat_context()
        items = ctx.items

        assert len(items) == 1
        assert "Current date and time" in (items[0].text_content or "")


# ---------------------------------------------------------------------------
# A2: sub_agent_call() helper
# ---------------------------------------------------------------------------


class TestSubAgentCall:
    """Verify the sub_agent_call standalone LLM helper."""

    @pytest.mark.asyncio
    async def test_returns_stripped_response_text(self):
        """sub_agent_call should return stripped response text."""
        mock_response = MagicMock()
        mock_response.text = "  Summary of the conversation.  "

        mock_stream = AsyncMock()
        mock_stream.collect = AsyncMock(return_value=mock_response)

        mock_llm = MagicMock()
        mock_llm.chat = MagicMock(return_value=mock_stream)

        with patch("agent.sub_agent.build_summary_llm", return_value=mock_llm):
            from agent.sub_agent import sub_agent_call

            result = await sub_agent_call(
                content="Some conversation transcript",
                instruction="Summarize this.",
            )

        assert result == "Summary of the conversation."
        mock_llm.chat.assert_called_once()

    @pytest.mark.asyncio
    async def test_passes_instruction_as_system_message(self):
        """sub_agent_call should set instruction as system and content as user."""
        mock_response = MagicMock()
        mock_response.text = "result"
        mock_stream = AsyncMock()
        mock_stream.collect = AsyncMock(return_value=mock_response)
        mock_llm = MagicMock()
        mock_llm.chat = MagicMock(return_value=mock_stream)

        with patch("agent.sub_agent.build_summary_llm", return_value=mock_llm):
            from agent.sub_agent import sub_agent_call

            await sub_agent_call(
                content="content here",
                instruction="You are a compressor.",
            )

        call_kwargs = mock_llm.chat.call_args
        chat_ctx = call_kwargs.kwargs.get("chat_ctx") or call_kwargs[1].get("chat_ctx")
        items = chat_ctx.items
        assert len(items) == 2
        assert items[0].role == "system"
        assert "You are a compressor" in (items[0].text_content or "")
        assert items[1].role == "user"
        assert "content here" in (items[1].text_content or "")


# ---------------------------------------------------------------------------
# A3: Context compression via on_user_turn_completed
# ---------------------------------------------------------------------------


def _make_large_chat_ctx(n_messages: int = 12, text_size: int = 2000):
    """Helper to build a ChatContext exceeding compression threshold."""
    from livekit.agents import ChatContext

    chat_ctx = ChatContext()
    contents = []
    for i in range(n_messages):
        role = "user" if i % 2 == 0 else "assistant"
        content = f"Turn {i}: {'x' * text_size}"
        chat_ctx.add_message(role=role, content=content)
        contents.append(content)
    return chat_ctx, contents


class TestContextCompression:
    """Verify the on_user_turn_completed compression hook."""

    @pytest.mark.asyncio
    async def test_no_compression_below_threshold(self):
        """Context below threshold should not trigger compression."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent.agent import NewsletterAssistant

        agent = NewsletterAssistant()

        from livekit.agents import ChatContext

        chat_ctx = ChatContext()
        chat_ctx.add_message(role="user", content="Hello")
        new_msg = MagicMock()

        with patch("agent.agent.sub_agent_call") as mock_sub:
            await agent.on_user_turn_completed(chat_ctx, new_msg)
            mock_sub.assert_not_called()

    @pytest.mark.asyncio
    async def test_compression_triggered_above_threshold(self):
        """Context above threshold should trigger sub_agent_call."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent.agent import COMPRESSION_THRESHOLD_CHARS, NewsletterAssistant

        agent = NewsletterAssistant()
        agent._activity = MagicMock()
        agent._activity.update_chat_ctx = AsyncMock()

        chat_ctx, _ = _make_large_chat_ctx()
        total_chars = sum(len(item.text_content or "") for item in chat_ctx.items)
        assert total_chars > COMPRESSION_THRESHOLD_CHARS

        new_msg = MagicMock()

        with patch(
            "agent.agent.sub_agent_call",
            new_callable=AsyncMock,
            return_value="Compressed summary.",
        ) as mock_sub:
            await agent.on_user_turn_completed(chat_ctx, new_msg)
            mock_sub.assert_called_once()

    @pytest.mark.asyncio
    async def test_compression_prompt_preserves_content_ids(self):
        """Compression instruction should mention preserving content_id references."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent.agent import NewsletterAssistant

        agent = NewsletterAssistant()
        agent._activity = MagicMock()
        agent._activity.update_chat_ctx = AsyncMock()

        chat_ctx, _ = _make_large_chat_ctx()
        new_msg = MagicMock()

        with patch(
            "agent.agent.sub_agent_call",
            new_callable=AsyncMock,
            return_value="Compressed.",
        ) as mock_sub:
            await agent.on_user_turn_completed(chat_ctx, new_msg)
            instruction = (
                mock_sub.call_args.kwargs.get("instruction") or mock_sub.call_args[0][1]
            )
            assert "content_id" in instruction

    @pytest.mark.asyncio
    async def test_compression_failure_does_not_raise(self):
        """If sub_agent_call fails, compression should silently fall through."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent.agent import NewsletterAssistant

        agent = NewsletterAssistant()
        chat_ctx, _ = _make_large_chat_ctx()
        new_msg = MagicMock()

        with patch(
            "agent.agent.sub_agent_call",
            new_callable=AsyncMock,
            side_effect=RuntimeError("LLM timeout"),
        ):
            # Should not raise
            await agent.on_user_turn_completed(chat_ctx, new_msg)

    @pytest.mark.asyncio
    async def test_compression_preserves_recent_messages(self):
        """After compression, recent N messages should remain verbatim."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent.agent import KEEP_RECENT_MESSAGES, NewsletterAssistant

        agent = NewsletterAssistant()
        agent._activity = MagicMock()
        agent._activity.update_chat_ctx = AsyncMock()

        chat_ctx, contents = _make_large_chat_ctx()
        new_msg = MagicMock()

        with patch(
            "agent.agent.sub_agent_call",
            new_callable=AsyncMock,
            return_value="Compressed earlier turns.",
        ):
            await agent.on_user_turn_completed(chat_ctx, new_msg)

        agent._activity.update_chat_ctx.assert_called_once()
        new_ctx = agent._activity.update_chat_ctx.call_args[0][0]
        new_items = new_ctx.items

        # Recent messages should be preserved at the end
        recent_texts = [item.text_content for item in new_items[-KEEP_RECENT_MESSAGES:]]
        expected_recent = contents[-KEEP_RECENT_MESSAGES:]
        for expected, actual in zip(expected_recent, recent_texts):
            assert expected == actual

    @pytest.mark.asyncio
    async def test_compressed_context_has_summary_plus_recent(self):
        """Compressed context should be: 1 summary message + recent messages."""
        mock_service = MagicMock()
        with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
            from agent.agent import KEEP_RECENT_MESSAGES, NewsletterAssistant

        agent = NewsletterAssistant()
        agent._activity = MagicMock()
        agent._activity.update_chat_ctx = AsyncMock()

        chat_ctx, _ = _make_large_chat_ctx()
        new_msg = MagicMock()

        with patch(
            "agent.agent.sub_agent_call",
            new_callable=AsyncMock,
            return_value="Compressed earlier turns.",
        ):
            await agent.on_user_turn_completed(chat_ctx, new_msg)

        new_ctx = agent._activity.update_chat_ctx.call_args[0][0]
        new_items = new_ctx.items

        # Should be 1 (compressed summary) + KEEP_RECENT_MESSAGES
        assert len(new_items) == 1 + KEEP_RECENT_MESSAGES
        assert "Compressed earlier turns." in (new_items[0].text_content or "")
