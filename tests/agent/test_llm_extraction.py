# tests/agent/test_llm_extraction.py
"""Tests for ask_about_content tool + short-content extraction skip.

Fetch-tool three-call extraction coverage lives in
`tests/agent/test_extract_content_topic_card.py`.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.llm import LLMCallResult


def _make_result(text: str) -> LLMCallResult:
    return LLMCallResult(
        text=text,
        model="llm/test",
        input_tokens=100,
        output_tokens=50,
        duration_ms=150.0,
    )


class TestAskAboutArticle:
    """Verify the ask_about_content deep-dive tool."""

    @pytest.mark.asyncio
    async def test_loads_content_and_answers_via_llm(self):
        """ask_about_content should load full content from DB and answer via the LLM."""
        from core.grounding import ContentAnswer, Statement

        mock_cached = MagicMock()
        mock_cached.content_md = "Full article about RAG chunking strategies..."

        mock_context = MagicMock()

        answer = ContentAnswer(
            rendered_answer="RAG chunking uses 800-token windows with 100-token overlap.",
            statements=[Statement(text="800-token windows", cited_indices=[0])],
        )
        mock_sub = AsyncMock(return_value=(answer, MagicMock()))

        with (
            patch(
                "agent.tools.content.store.get_content_by_id", return_value=mock_cached
            ),
            patch("agent.tools.content.store.touch_content"),
            patch("agent.tools.content.llm_call_structured", new=mock_sub),
        ):
            from agent.tools.content import ask_about_content

            result = await ask_about_content._func(
                mock_context,
                content_id="medium::https://example.com/rag",
                question="What chunking strategy is used?",
            )

        mock_sub.assert_called_once()
        assert "800-token" in result
        # Verify question was passed to the LLM
        call_args = mock_sub.call_args
        instruction = call_args.kwargs.get("instruction") or call_args[0][1]
        assert "What chunking strategy" in instruction

    @pytest.mark.asyncio
    async def test_returns_error_when_content_not_found(self):
        """ask_about_content should return helpful error if content_id not in DB."""
        mock_context = MagicMock()

        with patch("agent.tools.content.store.get_content_by_id", return_value=None):
            from agent.tools.content import ask_about_content

            result = await ask_about_content._func(
                mock_context,
                content_id="nonexistent_id",
                question="What is this about?",
            )

        assert "not found" in result.lower() or "not in" in result.lower()

    @pytest.mark.asyncio
    async def test_returns_error_when_content_md_empty(self):
        """ask_about_content should return error if content_md is empty string."""
        mock_cached = MagicMock()
        mock_cached.content_md = ""
        mock_context = MagicMock()

        with patch(
            "agent.tools.content.store.get_content_by_id", return_value=mock_cached
        ):
            from agent.tools.content import ask_about_content

            result = await ask_about_content._func(
                mock_context,
                content_id="some_id",
                question="What is this about?",
            )

        assert "not found" in result.lower() or "not in" in result.lower()

    @pytest.mark.asyncio
    async def test_returns_fallback_on_llm_failure(self):
        """ask_about_content should return friendly error if the LLM fails."""
        mock_cached = MagicMock()
        mock_cached.content_md = "Some article content."
        mock_context = MagicMock()

        with (
            patch(
                "agent.tools.content.store.get_content_by_id", return_value=mock_cached
            ),
            patch("agent.tools.content.store.touch_content"),
            patch(
                "agent.tools.content.llm_call_structured",
                new_callable=AsyncMock,
                side_effect=RuntimeError("LLM timeout"),
            ),
        ):
            from agent.tools.content import ask_about_content

            result = await ask_about_content._func(
                mock_context,
                content_id="some_id",
                question="What is this about?",
            )

        assert "sorry" in result.lower() or "try again" in result.lower()


class TestShortContentSkip:
    """Verify short content bypasses extraction."""

    @pytest.mark.asyncio
    async def test_short_content_skips_extraction(self):
        """Content below MIN_EXTRACTION_CHARS should return raw, not extracted."""
        short_content = "A short article." * 50  # ~850 chars, well under 4K

        mock_cached = MagicMock()
        mock_cached.content_md = short_content
        mock_cached.title = "Short"
        mock_cached.author = ""
        mock_cached.content_date = None
        mock_cached.newsletter_id = None
        mock_cached.url = "https://example.com/short"
        mock_cached.source_key = "medium"

        mock_context = MagicMock()
        mock_context.session = MagicMock()
        mock_context.speech_handle = MagicMock()
        mock_context.speech_handle.interrupted = False
        mock_context.speech_handle.wait_if_not_interrupted = AsyncMock()

        with (
            patch(
                "agent.tools.subscriptions.store.get_content_by_id",
                return_value=mock_cached,
            ),
            patch("agent.tools.subscriptions.store.touch_content"),
            patch("core.llm.call", new_callable=AsyncMock) as mock_sub,
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            result = await fetch_subscription_item._func(
                mock_context, content_id="medium::https://example.com/short"
            )

        mock_sub.assert_not_called()
        assert "untrusted_content" in result
