# Tests for the Langfuse per-turn tracing state machine.
#
# Mocks _langfuse_client.api.ingestion.batch() and verifies that
# emit_turn_trace, buffer_llm_metrics, flush_pending produce the
# correct ingestion events with proper buffering and pairing.

from unittest.mock import MagicMock, patch

import pytest

from agent import tracing


@pytest.fixture(autouse=True)
def _setup_tracing():
    """Set up tracing module state for each test."""
    mock_client = MagicMock()
    mock_client.api.ingestion.batch = MagicMock()

    with (
        patch.object(tracing, "_langfuse_client", mock_client),
        patch.object(tracing, "_environment", "testing"),
    ):
        tracing.set_session_id("test-session-001")
        yield mock_client


def _get_batch_calls(mock_client: MagicMock) -> list[dict]:
    """Extract TraceBody dicts (turn traces only) from all batch() calls."""
    results = []
    for call in mock_client.api.ingestion.batch.call_args_list:
        for event in call.kwargs.get("batch", call.args[0] if call.args else []):
            body = event.body
            # Only include trace creates (have session_id), skip span creates
            if not hasattr(body, "session_id"):
                continue
            results.append(
                {
                    "name": body.name,
                    "input": body.input,
                    "output": body.output,
                    "metadata": body.metadata,
                    "session_id": body.session_id,
                    "tags": body.tags,
                }
            )
    return results


def _get_observation_calls(mock_client: MagicMock) -> list[dict]:
    """Extract span observation dicts from batch() calls."""
    results = []
    for call in mock_client.api.ingestion.batch.call_args_list:
        for event in call.kwargs.get("batch", call.args[0] if call.args else []):
            body = event.body
            if hasattr(body, "trace_id"):
                results.append(
                    {
                        "name": body.name,
                        "input": body.input,
                        "output": body.output,
                        "metadata": body.metadata,
                    }
                )
    return results


# ---------------------------------------------------------------------------
# Basic turn pairing
# ---------------------------------------------------------------------------


class TestUserAssistantPairing:
    def test_user_then_assistant_pairs(self, _setup_tracing):
        tracing.emit_turn_trace(role="user", content="Hello")
        tracing.emit_turn_trace(role="assistant", content="Hi there!")

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1
        assert traces[0]["input"] == "Hello"
        assert traces[0]["output"] == "Hi there!"
        assert traces[0]["name"] == "session_turn_001"

    def test_assistant_without_user_has_null_input(self, _setup_tracing):
        tracing.emit_turn_trace(role="assistant", content="Good morning!")

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1
        assert traces[0]["input"] is None
        assert traces[0]["output"] == "Good morning!"

    def test_user_message_not_emitted_alone(self, _setup_tracing):
        tracing.emit_turn_trace(role="user", content="Hello")

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 0

    def test_multiple_turns(self, _setup_tracing):
        tracing.emit_turn_trace(role="assistant", content="Greeting")
        tracing.emit_turn_trace(role="user", content="Question")
        tracing.emit_turn_trace(role="assistant", content="Answer")

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 2
        assert traces[0]["name"] == "session_turn_001"
        assert traces[1]["name"] == "session_turn_002"
        assert traces[1]["input"] == "Question"
        assert traces[1]["output"] == "Answer"


# ---------------------------------------------------------------------------
# User speaks twice
# ---------------------------------------------------------------------------


class TestUserSpeaksTwice:
    def test_appends_with_newline(self, _setup_tracing):
        tracing.emit_turn_trace(role="user", content="Fetch this")
        tracing.emit_turn_trace(role="user", content="Actually that one")
        tracing.emit_turn_trace(role="assistant", content="OK")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["input"] == "Fetch this\nActually that one"


# ---------------------------------------------------------------------------
# Tool calls
# ---------------------------------------------------------------------------


class TestToolCalls:
    def test_tool_call_becomes_observation(self, _setup_tracing):
        tracing.emit_turn_trace(role="assistant", content="Fetching now.")
        tracing.emit_turn_trace(
            role="tool_call",
            content="",
            tool_name="fetch_user_content",
            tool_args='{"url": "https://example.com"}',
            tool_result="[extraction...]",
        )

        obs = _get_observation_calls(_setup_tracing)
        assert len(obs) == 1
        assert obs[0]["name"] == "tool:fetch_user_content"
        assert obs[0]["input"] == '{"url": "https://example.com"}'
        assert obs[0]["output"] == "[extraction...]"

    def test_tool_call_flushes_pending_user(self, _setup_tracing):
        tracing.emit_turn_trace(role="assistant", content="Greeting")
        tracing.emit_turn_trace(role="user", content="Fetch this URL")
        tracing.emit_turn_trace(
            role="tool_call",
            content="",
            tool_name="fetch_user_content",
            tool_args="{}",
            tool_result="result",
        )

        traces = _get_batch_calls(_setup_tracing)
        # Turn 1 = greeting, Turn 2 = user message flushed by tool call
        assert len(traces) == 2
        assert traces[1]["input"] == "Fetch this URL"
        assert traces[1]["output"] is None

    def test_tool_without_pending_user_no_extra_turn(self, _setup_tracing):
        tracing.emit_turn_trace(role="assistant", content="Let me check.")
        tracing.emit_turn_trace(
            role="tool_call",
            content="",
            tool_name="list_newsletters",
            tool_args="{}",
            tool_result="[]",
        )

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1  # Only the assistant turn, no extra


# ---------------------------------------------------------------------------
# LLM metrics buffering
# ---------------------------------------------------------------------------


class TestLLMMetrics:
    def test_metrics_attached_to_next_assistant_turn(self, _setup_tracing):
        tracing.buffer_llm_metrics(
            model="openai/gpt-4.1-mini",
            input_tokens=2000,
            output_tokens=100,
            ttft_ms=500.0,
            is_fallback=False,
        )
        tracing.emit_turn_trace(role="assistant", content="Response")

        traces = _get_batch_calls(_setup_tracing)
        meta = traces[0]["metadata"]
        assert meta["model"] == "openai/gpt-4.1-mini"
        assert meta["input_tokens"] == 2000
        assert meta["output_tokens"] == 100
        assert meta["ttft_ms"] == 500
        assert meta["is_fallback"] is False

    def test_metrics_cleared_after_use(self, _setup_tracing):
        tracing.buffer_llm_metrics(
            model="openai/gpt-4.1-mini",
            input_tokens=2000,
            output_tokens=100,
            ttft_ms=500.0,
            is_fallback=False,
        )
        tracing.emit_turn_trace(role="assistant", content="Response 1")
        tracing.emit_turn_trace(role="assistant", content="Response 2")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[1]["metadata"] is None  # No stale metrics


# ---------------------------------------------------------------------------
# ChatMessage metadata (interrupted, transcript_confidence)
# ---------------------------------------------------------------------------


class TestChatMessageMetadata:
    def test_interrupted_flag(self, _setup_tracing):
        tracing.emit_turn_trace(
            role="assistant", content="Good morn—", interrupted=True
        )

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["metadata"]["interrupted"] is True

    def test_transcript_confidence_buffered_from_user(self, _setup_tracing):
        tracing.emit_turn_trace(
            role="user", content="Hello", transcript_confidence=0.92
        )
        tracing.emit_turn_trace(role="assistant", content="Hi!")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["metadata"]["transcript_confidence"] == 0.92

    def test_transcript_confidence_cleared_after_use(self, _setup_tracing):
        tracing.emit_turn_trace(
            role="user", content="Hello", transcript_confidence=0.92
        )
        tracing.emit_turn_trace(role="assistant", content="Hi!")
        tracing.emit_turn_trace(role="assistant", content="Anything else?")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[1]["metadata"] is None


# ---------------------------------------------------------------------------
# flush_pending
# ---------------------------------------------------------------------------


class TestFlushPending:
    def test_flushes_pending_user_message(self, _setup_tracing):
        tracing.emit_turn_trace(role="user", content="Last words")
        tracing.flush_pending()

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1
        assert traces[0]["input"] == "Last words"
        assert traces[0]["output"] is None

    def test_noop_when_nothing_pending(self, _setup_tracing):
        tracing.flush_pending()

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 0

    def test_noop_after_assistant_consumed_user(self, _setup_tracing):
        tracing.emit_turn_trace(role="user", content="Hello")
        tracing.emit_turn_trace(role="assistant", content="Hi!")
        tracing.flush_pending()

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1  # Only the paired turn


# ---------------------------------------------------------------------------
# Turn numbering
# ---------------------------------------------------------------------------


class TestTurnNumbering:
    def test_three_digit_padding(self, _setup_tracing):
        tracing.emit_turn_trace(role="assistant", content="Turn 1")
        tracing.emit_turn_trace(role="assistant", content="Turn 2")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["name"] == "session_turn_001"
        assert traces[1]["name"] == "session_turn_002"

    def test_initial_turn_count_on_rejoin(self, _setup_tracing):
        tracing.set_session_id("rejoin-session", initial_turn_count=5)
        tracing.emit_turn_trace(role="assistant", content="Welcome back")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["name"] == "session_turn_006"

    def test_session_id_reset_clears_buffers(self, _setup_tracing):
        tracing.emit_turn_trace(role="user", content="Pending message")
        tracing.buffer_llm_metrics(
            model="test", input_tokens=1, output_tokens=1, ttft_ms=1, is_fallback=False
        )
        tracing.set_session_id("new-session")
        tracing.emit_turn_trace(role="assistant", content="Fresh start")

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1
        assert traces[0]["input"] is None  # Old user message was cleared
        assert traces[0]["metadata"] is None  # Old LLM metrics were cleared


# ---------------------------------------------------------------------------
# No-op when Langfuse not configured
# ---------------------------------------------------------------------------


class TestDisabledTracing:
    def test_noop_without_client(self):
        with patch.object(tracing, "_langfuse_client", None):
            tracing.set_session_id("no-client")
            tracing.emit_turn_trace(role="user", content="Hello")
            tracing.emit_turn_trace(role="assistant", content="Hi")
            tracing.flush_pending()
            # No error raised

    def test_noop_without_session_id(self, _setup_tracing):
        with patch.object(tracing, "_session_id", None):
            tracing.emit_turn_trace(role="assistant", content="Hi")
            traces = _get_batch_calls(_setup_tracing)
            assert len(traces) == 0
