# tests/agent/test_sub_agent_extraction.py
"""Tests for Phase B: sub-agent rich extraction.

Covers:
- B1: sub_agent_call() helper
- B2: Fetch tools return extraction instead of raw content
- B3: ask_about_content tool
"""

import asyncio

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agent.sub_agent import SubAgentResult


def _make_result(text: str) -> SubAgentResult:
    """Create a SubAgentResult with dummy metrics for test mocks."""
    return SubAgentResult(
        text=text,
        model="sub_agent/test",
        input_tokens=100,
        output_tokens=50,
        duration_ms=150.0,
    )


# ---------------------------------------------------------------------------
# B1: sub_agent_call() helper
# ---------------------------------------------------------------------------


class TestSubAgentCall:
    """Verify the sub_agent_call standalone LLM helper."""

    @pytest.mark.asyncio
    async def test_returns_stripped_response_text(self):
        """sub_agent_call should return stripped response text."""
        mock_response = MagicMock()
        mock_response.text = "  Extracted key points.  "

        mock_stream = AsyncMock()
        mock_stream.collect = AsyncMock(return_value=mock_response)

        mock_llm = MagicMock()
        mock_llm.chat = MagicMock(return_value=mock_stream)

        mock_llm._label = "test/primary"
        mock_llm._attempt_timeout = 5.0
        with patch("agent.sub_agent.build_sub_agent_chain", return_value=[mock_llm]):
            from agent.sub_agent import sub_agent_call

            result = await sub_agent_call(
                content="Some article content",
                instruction="Extract key points.",
            )

        assert isinstance(result, SubAgentResult)
        assert result.text == "Extracted key points."
        assert result.model.startswith("sub_agent/")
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

        mock_llm._label = "test/primary"
        mock_llm._attempt_timeout = 5.0
        with patch("agent.sub_agent.build_sub_agent_chain", return_value=[mock_llm]):
            from agent.sub_agent import sub_agent_call

            await sub_agent_call(
                content="article text here",
                instruction="You are an extractor.",
            )

        call_kwargs = mock_llm.chat.call_args
        chat_ctx = call_kwargs.kwargs.get("chat_ctx") or call_kwargs[1].get("chat_ctx")
        items = chat_ctx.items
        assert len(items) == 2
        assert items[0].role == "system"
        assert "You are an extractor" in (items[0].text_content or "")
        assert items[1].role == "user"
        assert "article text here" in (items[1].text_content or "")

    @pytest.mark.asyncio
    async def test_llm_failure_wraps_and_preserves_original_as_cause(self):
        """Chain-final failure raises RuntimeError('all backends failed') with
        the upstream exception on __cause__ — callers can `except RuntimeError`
        instead of pattern-matching against whichever upstream type
        (TimeoutError, httpx.HTTPError, ...) the backend produced.
        Caller-context notes attached via PEP 678."""
        original = RuntimeError("upstream LLM returned 503")
        mock_stream = AsyncMock()
        mock_stream.collect = AsyncMock(side_effect=original)
        mock_llm = MagicMock()
        mock_llm.chat = MagicMock(return_value=mock_stream)

        mock_llm._label = "test/primary"
        mock_llm._attempt_timeout = 5.0
        with patch("agent.sub_agent.build_sub_agent_chain", return_value=[mock_llm]):
            from agent.sub_agent import sub_agent_call

            with pytest.raises(RuntimeError, match="all backends failed") as ei:
                await sub_agent_call(
                    content="some content",
                    instruction="extract things",
                    caller_name="ask_about_content",
                    session_id="sess-abc-123",
                )

        # Wrapper raised; original on __cause__ so callers + Langfuse keep the
        # diagnostic trail.
        assert ei.value.__cause__ is original
        # Notes attached with caller context
        notes = "\n".join(getattr(ei.value, "__notes__", []))
        assert "caller=ask_about_content" in notes
        assert "session=sess-abc-123" in notes
        assert "last_attempted=sub_agent/" in notes
        assert "content_len=12" in notes  # len("some content")
        assert "instruction_len=14" in notes  # len("extract things")

    @pytest.mark.asyncio
    async def test_records_actual_backend_label_on_primary_success(self):
        """When primary succeeds, model_label is the primary backend's label
        (not the FallbackAdapter wrapper name) and is_fallback is False."""
        mock_response = MagicMock()
        mock_response.text = "ok"
        mock_response.usage = None
        mock_stream = AsyncMock()
        mock_stream.collect = AsyncMock(return_value=mock_response)
        primary = MagicMock()
        primary._label = "ollama/gemma4:31b-cloud"
        primary._attempt_timeout = 5.0
        primary.chat = MagicMock(return_value=mock_stream)
        fallback = MagicMock()
        fallback._label = "openai/gpt-4.1-mini"
        fallback._attempt_timeout = 10.0

        with patch(
            "agent.sub_agent.build_sub_agent_chain", return_value=[primary, fallback]
        ):
            from agent.sub_agent import sub_agent_call

            result = await sub_agent_call(content="x" * 100, instruction="y")

        assert result.model == "sub_agent/ollama/gemma4:31b-cloud"
        # Fallback backend must not be touched if primary won.
        fallback.chat.assert_not_called()

    @pytest.mark.asyncio
    async def test_falls_through_to_fallback_on_primary_exception(self):
        """When primary raises, fallback runs and model_label reflects the
        actual fallback backend that produced the result."""
        primary_stream = AsyncMock()
        primary_stream.collect = AsyncMock(side_effect=RuntimeError("503 from primary"))
        primary = MagicMock()
        primary._label = "ollama/gemma4:31b-cloud"
        primary._attempt_timeout = 5.0
        primary.chat = MagicMock(return_value=primary_stream)

        fallback_response = MagicMock()
        fallback_response.text = "from fallback"
        fallback_response.usage = None
        fallback_stream = AsyncMock()
        fallback_stream.collect = AsyncMock(return_value=fallback_response)
        fallback = MagicMock()
        fallback._label = "openai/gpt-4.1-mini"
        fallback._attempt_timeout = 10.0
        fallback.chat = MagicMock(return_value=fallback_stream)

        with patch(
            "agent.sub_agent.build_sub_agent_chain", return_value=[primary, fallback]
        ):
            from agent.sub_agent import sub_agent_call

            result = await sub_agent_call(content="x" * 100, instruction="y")

        assert result.text == "from fallback"
        assert result.model == "sub_agent/openai/gpt-4.1-mini"
        primary.chat.assert_called_once()
        fallback.chat.assert_called_once()

    @pytest.mark.asyncio
    async def test_primary_timeout_closes_stream_before_falling_through(self):
        """When primary times out, sub_agent_call must aclose() the cancelled
        stream so its connection-pool slot releases. Leak fires on every
        primary timeout (~2/3 of arxiv fetches), so the close path is
        load-bearing in production even though tests can't observe leakage
        directly."""

        async def _never_returns() -> object:
            await asyncio.sleep(10)
            raise AssertionError("should have been cancelled")

        primary_stream = AsyncMock()
        primary_stream.collect = MagicMock(side_effect=_never_returns)
        primary_stream.aclose = AsyncMock()
        primary = MagicMock()
        primary._label = "ollama/gemma4:31b-cloud"
        primary._attempt_timeout = 0.05  # trip wait_for immediately
        primary.chat = MagicMock(return_value=primary_stream)

        fallback_response = MagicMock()
        fallback_response.text = "from fallback"
        fallback_response.usage = None
        fallback_stream = AsyncMock()
        fallback_stream.collect = AsyncMock(return_value=fallback_response)
        fallback = MagicMock()
        fallback._label = "openai/gpt-4.1-mini"
        fallback._attempt_timeout = 5.0
        fallback.chat = MagicMock(return_value=fallback_stream)

        with patch(
            "agent.sub_agent.build_sub_agent_chain", return_value=[primary, fallback]
        ):
            from agent.sub_agent import sub_agent_call

            result = await sub_agent_call(content="x" * 100, instruction="y")

        assert result.text == "from fallback"
        primary_stream.aclose.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_aclose_cancelled_error_does_not_abort_chain(self):
        """LiveKit's stream.aclose() awaits a _metrics_task that gets
        cancelled by our wait_for timeout, re-raising CancelledError out of
        aclose(). The chain must still move to the fallback backend — this
        is what makes the fallback chain useful on production arxiv timeouts.
        """

        async def _never_returns() -> object:
            await asyncio.sleep(10)
            raise AssertionError("should have been cancelled")

        primary_stream = AsyncMock()
        primary_stream.collect = MagicMock(side_effect=_never_returns)
        primary_stream.aclose = AsyncMock(side_effect=asyncio.CancelledError())
        primary = MagicMock()
        primary._label = "ollama/gemma4:31b-cloud"
        primary._attempt_timeout = 0.05
        primary.chat = MagicMock(return_value=primary_stream)

        fallback_response = MagicMock()
        fallback_response.text = "from fallback"
        fallback_response.usage = None
        fallback_stream = AsyncMock()
        fallback_stream.collect = AsyncMock(return_value=fallback_response)
        fallback = MagicMock()
        fallback._label = "openai/gpt-4.1-mini"
        fallback._attempt_timeout = 5.0
        fallback.chat = MagicMock(return_value=fallback_stream)

        with patch(
            "agent.sub_agent.build_sub_agent_chain", return_value=[primary, fallback]
        ):
            from agent.sub_agent import sub_agent_call

            result = await sub_agent_call(content="x" * 100, instruction="y")

        assert result.text == "from fallback"
        assert result.model == "sub_agent/openai/gpt-4.1-mini"
        fallback.chat.assert_called_once()

    @pytest.mark.asyncio
    async def test_raises_when_every_backend_fails(self):
        """When every backend fails, raise a stable RuntimeError wrapping the
        last upstream exception on __cause__. Notes attribute the failure to
        the last attempted backend."""
        primary_stream = AsyncMock()
        primary_stream.collect = AsyncMock(side_effect=RuntimeError("primary down"))
        primary = MagicMock()
        primary._label = "ollama/gemma4:31b-cloud"
        primary._attempt_timeout = 5.0
        primary.chat = MagicMock(return_value=primary_stream)

        fallback_last = RuntimeError("fallback also down")
        fallback_stream = AsyncMock()
        fallback_stream.collect = AsyncMock(side_effect=fallback_last)
        fallback = MagicMock()
        fallback._label = "openai/gpt-4.1-mini"
        fallback._attempt_timeout = 10.0
        fallback.chat = MagicMock(return_value=fallback_stream)

        with patch(
            "agent.sub_agent.build_sub_agent_chain", return_value=[primary, fallback]
        ):
            from agent.sub_agent import sub_agent_call

            with pytest.raises(RuntimeError, match="all backends failed") as ei:
                await sub_agent_call(content="x" * 100, instruction="y")

        assert ei.value.__cause__ is fallback_last
        notes = "\n".join(getattr(ei.value, "__notes__", []))
        assert "last_attempted=sub_agent/openai/gpt-4.1-mini" in notes


# ---------------------------------------------------------------------------
# B2: Fetch tools return extraction instead of raw content
# ---------------------------------------------------------------------------


class TestFetchToolExtraction:
    """Verify fetch tools call sub-agent for extraction."""

    @pytest.mark.asyncio
    async def test_fetch_listing_article_returns_extraction_not_raw(self):
        """fetch_subscription_item should return sub-agent extraction, not raw content."""
        raw_content = "x" * 20_000  # large article
        extraction = "Key points: 1. AI is evolving. 2. RAG is important."

        mock_cached = MagicMock()
        mock_cached.content_md = raw_content
        mock_cached.title = "Test Article"
        mock_cached.author = "Author"
        mock_cached.content_date = None
        mock_cached.newsletter_id = None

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
            patch(
                "agent.tools.subscriptions.store.make_content_id",
                return_value="test_id",
            ),
            patch("agent.tools.subscriptions.store.touch_content"),
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_result(extraction),
            ) as mock_sub,
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            result = await fetch_subscription_item._func(
                mock_context, url="https://example.com/article", source="medium"
            )

        mock_sub.assert_called_once()
        assert extraction in result
        assert "[content_id:" in result
        assert "<extraction>" in result
        # Raw content should NOT be in the result
        assert raw_content not in result

    @pytest.mark.asyncio
    async def test_fetch_falls_back_to_raw_on_extraction_failure(self):
        """If sub-agent fails, fetch should fall back to truncated raw content."""
        raw_content = "x" * 20_000
        mock_cached = MagicMock()
        mock_cached.content_md = raw_content
        mock_cached.title = "Test"
        mock_cached.author = ""
        mock_cached.content_date = None
        mock_cached.newsletter_id = None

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
            patch(
                "agent.tools.subscriptions.store.make_content_id",
                return_value="test_id",
            ),
            patch("agent.tools.subscriptions.store.touch_content"),
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                side_effect=RuntimeError("LLM timeout"),
            ),
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            result = await fetch_subscription_item._func(
                mock_context, url="https://example.com/article", source="medium"
            )

        # Should fall back to truncated raw content
        assert result is not None
        assert "untrusted_content" in result

    @pytest.mark.asyncio
    async def test_full_content_passed_to_sub_agent(self):
        """Full article content (not truncated) should be passed to sub-agent."""
        raw_content = "x" * 20_000
        extraction = "Full extraction of all points."

        mock_cached = MagicMock()
        mock_cached.content_md = raw_content
        mock_cached.title = "Test"
        mock_cached.author = ""
        mock_cached.content_date = None
        mock_cached.newsletter_id = None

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
            patch(
                "agent.tools.subscriptions.store.make_content_id",
                return_value="test_id",
            ),
            patch("agent.tools.subscriptions.store.touch_content"),
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_result(extraction),
            ) as mock_sub,
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            await fetch_subscription_item._func(
                mock_context,
                url="https://example.com/article",
                source="medium",
            )

        mock_sub.assert_called_once()
        # Full content should have been passed to sub-agent (no truncation)
        call_args = mock_sub.call_args
        content_arg = call_args.kwargs.get("content") or call_args[0][0]
        assert len(content_arg) == len(raw_content)


# ---------------------------------------------------------------------------
# B3: ask_about_content tool
# ---------------------------------------------------------------------------


class TestAskAboutArticle:
    """Verify the ask_about_content deep-dive tool."""

    @pytest.mark.asyncio
    async def test_loads_content_and_answers_via_sub_agent(self):
        """ask_about_content should load full content from DB and answer via sub-agent."""
        mock_cached = MagicMock()
        mock_cached.content_md = "Full article about RAG chunking strategies..."

        mock_context = MagicMock()

        with (
            patch(
                "agent.tools.content.store.get_content_by_id", return_value=mock_cached
            ),
            patch("agent.tools.content.store.touch_content"),
            patch(
                "agent.tools.content.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_result(
                    "RAG chunking uses 800-token windows with 100-token overlap."
                ),
            ) as mock_sub,
        ):
            from agent.tools.content import ask_about_content

            result = await ask_about_content._func(
                mock_context,
                content_id="medium::https://example.com/rag",
                question="What chunking strategy is used?",
            )

        mock_sub.assert_called_once()
        assert "800-token" in result
        # Verify question was passed to sub-agent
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
    async def test_returns_fallback_on_sub_agent_failure(self):
        """ask_about_content should return friendly error if sub-agent fails."""
        mock_cached = MagicMock()
        mock_cached.content_md = "Some article content."
        mock_context = MagicMock()

        with (
            patch(
                "agent.tools.content.store.get_content_by_id", return_value=mock_cached
            ),
            patch("agent.tools.content.store.touch_content"),
            patch(
                "agent.tools.content.sub_agent_call",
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
            patch(
                "agent.tools.subscriptions.store.make_content_id",
                return_value="test_id",
            ),
            patch("agent.tools.subscriptions.store.touch_content"),
            patch("agent.sub_agent.sub_agent_call", new_callable=AsyncMock) as mock_sub,
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            result = await fetch_subscription_item._func(
                mock_context, url="https://example.com/short", source="medium"
            )

        mock_sub.assert_not_called()
        assert "untrusted_content" in result
