# tests/agent/test_context_compression.py
"""Tests for A1: Preferences removal and prompt reorder."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch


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

    @patch("agent.memory.context.session_store")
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

    @patch("agent.memory.context.session_store")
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

    @patch("agent.memory.context.session_store")
    def test_timestamp_only_when_no_summaries(self, mock_store):
        """With no summaries, context should still have timestamp."""
        mock_store.get_recent_sessions.return_value = []

        from agent.memory import build_chat_context

        ctx = build_chat_context()
        items = ctx.items

        assert len(items) == 1
        assert "Current date and time" in (items[0].text_content or "")
