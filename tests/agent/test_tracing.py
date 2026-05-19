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
            tool_name="fetch_subscription",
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
# Lens injection buffering — metadata on the turn + child span observation
# ---------------------------------------------------------------------------


class TestLensBuffer:
    def test_lens_meta_attached_to_assistant_turn(self, _setup_tracing):
        tracing.buffer_lens(
            lens_name="critical",
            chosen_by="override",
            facts_count=3,
            composed_message="Apply the critical lens. Relevant about you:\n- expertise: Python",
        )
        tracing.emit_turn_trace(role="user", content="summarise this")
        tracing.emit_turn_trace(role="assistant", content="Critical take...")

        traces = _get_batch_calls(_setup_tracing)
        meta = traces[0]["metadata"]
        assert meta["lens"] == "critical"
        assert meta["lens_chosen_by"] == "override"
        assert meta["lens_facts_count"] == 3

    def test_lens_message_appears_in_chat_array_input(self, _setup_tracing):
        """When lens is buffered, trace.input is a chat-message array
        with the system message first, then the user message."""
        tracing.buffer_lens(
            lens_name="explore",
            chosen_by="inferred",
            facts_count=0,
            composed_message="Treat this as new territory; suppress profile.",
        )
        tracing.emit_turn_trace(role="user", content="tell me about CRDTs")
        tracing.emit_turn_trace(role="assistant", content="Here's a broader view...")

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1
        chat = traces[0]["input"]
        assert isinstance(chat, list)
        assert chat[0] == {
            "role": "system",
            "content": "Treat this as new territory; suppress profile.",
        }
        assert chat[1] == {"role": "user", "content": "tell me about CRDTs"}

    def test_no_child_span_for_lens(self, _setup_tracing):
        """The chat-array input replaces the old lens:<name> child span —
        no separate observation should be created."""
        tracing.buffer_lens(
            lens_name="applicability",
            chosen_by="default",
            facts_count=2,
            composed_message="Apply the user's role frame.",
        )
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(role="assistant", content="hello")

        obs = _get_observation_calls(_setup_tracing)
        assert not any(o["name"].startswith("lens:") for o in obs)

    def test_lens_buffer_cleared_after_use(self, _setup_tracing):
        tracing.buffer_lens(
            lens_name="applicability",
            chosen_by="default",
            facts_count=2,
            composed_message="Apply the user's role frame.",
        )
        tracing.emit_turn_trace(role="assistant", content="Response 1")
        tracing.emit_turn_trace(role="assistant", content="Response 2")

        traces = _get_batch_calls(_setup_tracing)
        # Second turn must not re-attach stale lens metadata.
        assert traces[1]["metadata"] is None or "lens" not in (
            traces[1]["metadata"] or {}
        )
        # And second turn must fall back to bare-string input (no stale chat array).
        assert traces[1]["input"] is None or isinstance(traces[1]["input"], str)

    def test_bare_string_input_when_no_lens_buffered(self, _setup_tracing):
        """Vanilla turns (no lens injection) keep the bare-string input shape."""
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(role="assistant", content="hello")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["input"] == "hi"  # not a list

    def test_all_injected_system_messages_appear_in_chat_array(self, _setup_tracing):
        """`session_turn_NNN.input` mirrors the per-turn
        shaping the LLM saw — Topic Card + Profile Card + lens + policy
        directive, in the same order the agent appended them to chat_ctx,
        followed by the user message. The goal is the per-turn trace
        view tells you what produced the response without drilling into
        the parent `voice_session > llm_node > llm_request` observation.
        """
        tracing.buffer_topic_card(
            content_id="medium-xyz",
            attrs_count=5,
            composed_message="Topic card:\n- core_mechanism: lock weights once",
        )
        tracing.buffer_profile_card(
            attrs_count=4,
            source="card",
            composed_message="User profile:\n- curiosity: RAG retrieval quality",
        )
        tracing.buffer_lens(
            lens_name="applicability",
            chosen_by="default",
            facts_count=0,
            composed_message="When you are answering a substantive question…",
        )
        tracing.buffer_policy(
            intent="mechanism",
            opening_angle="explain",
            hook_anchor="lock weights once",
            next_move_type="paraphrase_check",
            content_id="medium-xyz",
            composed_message="Shape this turn as: explain. Anchor on: lock weights once. Next move: paraphrase_check.",
        )
        tracing.emit_turn_trace(role="user", content="how does this work?")
        tracing.emit_turn_trace(role="assistant", content="It works by…")

        traces = _get_batch_calls(_setup_tracing)
        chat = traces[0]["input"]
        assert isinstance(chat, list)
        # Order matches what the LLM actually saw on the LiveKit side:
        # Topic Card → Profile Card → lens → policy directive → user.
        assert chat[0]["role"] == "system"
        assert "Topic card" in chat[0]["content"]
        assert chat[1]["role"] == "system"
        assert "User profile" in chat[1]["content"]
        assert chat[2]["role"] == "system"
        assert "When you are answering" in chat[2]["content"]
        assert chat[3]["role"] == "system"
        assert "Shape this turn as" in chat[3]["content"]
        assert chat[4] == {"role": "user", "content": "how does this work?"}

    def test_partial_injection_only_includes_buffered_messages(self, _setup_tracing):
        """When Topic Card is empty (e.g. arxiv content with no extracted
        Topic Card) the input array skips that slot — the operator sees
        only what was actually injected this turn, not phantom empty rows.
        """
        # Topic Card omitted. Profile + lens + policy injected.
        tracing.buffer_profile_card(
            attrs_count=4, source="card", composed_message="User profile:\n- role: x"
        )
        tracing.buffer_lens(
            lens_name="applicability",
            chosen_by="default",
            facts_count=0,
            composed_message="Lens instruction here",
        )
        tracing.buffer_policy(
            intent="mechanism",
            opening_angle="explain",
            hook_anchor=None,
            next_move_type="paraphrase_check",
            content_id=None,
            composed_message="Shape this turn as: explain. Next move: paraphrase_check.",
        )
        tracing.emit_turn_trace(role="user", content="why?")
        tracing.emit_turn_trace(role="assistant", content="because…")

        traces = _get_batch_calls(_setup_tracing)
        chat = traces[0]["input"]
        assert isinstance(chat, list)
        assert len(chat) == 4  # profile + lens + policy + user, no topic
        assert "User profile" in chat[0]["content"]
        assert "Lens instruction" in chat[1]["content"]
        assert "Shape this turn" in chat[2]["content"]
        assert chat[3]["role"] == "user"

    def test_all_buffered_messages_cleared_after_use(self, _setup_tracing):
        """Topic Card / Profile Card / Policy buffers all reset alongside the lens buffer after
        the assistant turn emits."""
        tracing.buffer_topic_card(
            content_id="x", attrs_count=1, composed_message="Topic card: x"
        )
        tracing.buffer_profile_card(
            attrs_count=1, source="card", composed_message="User profile: y"
        )
        tracing.buffer_policy(
            intent="mechanism",
            opening_angle="explain",
            hook_anchor=None,
            next_move_type="paraphrase_check",
            content_id=None,
            composed_message="Shape this turn as: explain.",
        )
        tracing.emit_turn_trace(role="assistant", content="turn 1")
        tracing.emit_turn_trace(role="assistant", content="turn 2")

        traces = _get_batch_calls(_setup_tracing)
        # Second turn must not re-attach stale chat-array entries.
        second = traces[1]["input"]
        assert second is None or isinstance(second, str)


# ---------------------------------------------------------------------------
# Explicit trace_id override on add_sub_agent_observation
# ---------------------------------------------------------------------------


class TestSubAgentObservationTraceIdOverride:
    """`add_sub_agent_observation` accepts an explicit `trace_id` so the
    caller can pin the observation to the turn that triggered it, even
    when `_last_turn_trace_id` has advanced by the time the regen
    completes. Required by daemon-thread regens (profile_processor) where
    the LLM call may complete 5–30s after the originating turn."""

    def _last_observation_trace_id(self, mock_client) -> str | None:
        """Pull the trace_id off the most recent SpanCreate body."""
        last = None
        for call in mock_client.api.ingestion.batch.call_args_list:
            for event in call.kwargs.get("batch", call.args[0] if call.args else []):
                body = event.body
                if hasattr(body, "trace_id"):
                    last = body.trace_id
        return last

    def test_explicit_trace_id_overrides_last_turn(self, _setup_tracing):
        """When `trace_id` is supplied, the SpanCreate uses it regardless
        of the current `_last_turn_trace_id`."""
        # Establish a "current turn" so _last_turn_trace_id is populated.
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(role="assistant", content="hi back")
        current = tracing._last_turn_trace_id
        assert current is not None

        # Now post a sub-agent observation pinned to a DIFFERENT trace.
        triggering_trace = "trace-snapshot-from-earlier-turn"
        tracing.add_sub_agent_observation(
            name="sub_agent:profile_processor",
            instruction="Canonicalise.",
            content="role: scientist",
            output="{}",
            model="sub_agent/test",
            input_tokens=1,
            output_tokens=1,
            duration_ms=10.0,
            trace_id=triggering_trace,
        )

        # The most recent observation attaches to the SNAPSHOT trace,
        # not whatever `_last_turn_trace_id` is at execution time.
        assert self._last_observation_trace_id(_setup_tracing) == triggering_trace

    def test_default_fallback_prefers_pending_over_last_turn(self, _setup_tracing):
        """Sub-agent calls from inside `on_user_turn_completed` (e.g. the
        intent classifier) fire BEFORE the assistant emit advances
        `_last_turn_trace_id` to the new turn. Reading the bare global
        in those cases attributes the observation to the PREVIOUS turn.

        Observed empirically in session newsletter-76f9d29d5a30 — the
        `sub_agent:intent_classifier` for the "What is the Hardware Graph
        Engine" question landed on session_turn_006 (prior assistant
        emit) instead of session_turn_007 (the question's own turn).

        Fix: the trace_id fallback inside `_add_observation_to_last_turn`
        prefers `_pending_turn_trace_id` when present.
        """
        # Establish a previous turn so _last_turn_trace_id is populated.
        tracing.emit_turn_trace(role="user", content="prior")
        tracing.emit_turn_trace(role="assistant", content="reply")
        previous_turn = tracing._last_turn_trace_id

        # New user turn arrives — pre-allocation fires.
        tracing.emit_turn_trace(role="user", content="new question")
        in_flight = tracing._pending_turn_trace_id
        assert in_flight is not None and in_flight != previous_turn

        # Sub-agent call from inside on_user_turn_completed (intent
        # classifier) runs BEFORE any assistant/tool_call emit. With the
        # fallback fix, the observation should attach to the IN-FLIGHT
        # turn, not the previous one.
        tracing.add_sub_agent_observation(
            name="sub_agent:intent_classifier",
            instruction="Classify.",
            content="new question",
            output="mechanism",
            model="sub_agent/test",
            duration_ms=5.0,
        )

        assert self._last_observation_trace_id(_setup_tracing) == in_flight

    def test_user_emit_pre_allocates_turn_trace_id_for_in_flight_tools(
        self, _setup_tracing
    ):
        """LiveKit fires `function_tools_executed` AFTER the tool body runs.
        That means a tool that triggers `schedule_regeneration` (e.g.
        `update_profile`) runs BEFORE the tool_call's `_emit_turn` advances
        `_last_turn_trace_id`. Without pre-allocation, the snapshot lands
        on the PREVIOUS turn's trace_id — verified empirically in
        2026-05-19 live-session review of PR #292.

        Fix: when the user emit fires, pre-allocate the upcoming turn's
        trace_id so a tool-time snapshot reads the correct value. The
        eventual `_emit_turn` reuses the pre-allocated id.
        """
        # Emit a previous assistant turn so _last_turn_trace_id has a value.
        tracing.emit_turn_trace(role="user", content="prior")
        tracing.emit_turn_trace(role="assistant", content="reply")
        previous_turn = tracing._last_turn_trace_id

        # New user turn arrives. The pre-allocated trace_id is NOT yet
        # _last_turn_trace_id (the trace hasn't been emitted yet), but the
        # snapshot helper should already see it.
        tracing.emit_turn_trace(role="user", content="trigger a tool")
        snapshot = tracing.snapshot_current_turn_trace_id()
        assert snapshot is not None
        assert snapshot != previous_turn  # NOT the previous turn

        # When the tool_call emit eventually fires, _emit_turn reuses the
        # pre-allocated id — observations from the user-input phase and the
        # tool-call emission converge on the same turn trace.
        tracing.emit_turn_trace(
            role="tool_call",
            content="",
            tool_name="update_profile",
            tool_args="{}",
            tool_result="ok",
        )
        assert tracing._last_turn_trace_id == snapshot

    def test_no_trace_id_falls_back_to_last_turn(self, _setup_tracing):
        """Default behaviour preserved: omit the kwarg → uses
        `_last_turn_trace_id` (the pre-Phase-3.5 behaviour)."""
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(role="assistant", content="hi back")
        current = tracing._last_turn_trace_id

        tracing.add_sub_agent_observation(
            name="sub_agent:intent_classifier",
            instruction="Classify.",
            content="What can you do?",
            output="mechanism",
            model="sub_agent/test",
            duration_ms=5.0,
        )

        assert self._last_observation_trace_id(_setup_tracing) == current


# ---------------------------------------------------------------------------
# Topic Card / Profile Card / Response Policy metadata buffers
# ---------------------------------------------------------------------------


class TestPolicyBuffer:
    def test_policy_meta_attached_to_assistant_turn(self, _setup_tracing):
        tracing.buffer_policy(
            intent="applicability",
            opening_angle="apply",
            hook_anchor="vector store",
            next_move_type="suggest_action",
            content_id="medium-abc123",
        )
        tracing.emit_turn_trace(role="user", content="how do I use this?")
        tracing.emit_turn_trace(role="assistant", content="Try wiring it to…")

        traces = _get_batch_calls(_setup_tracing)
        meta = traces[0]["metadata"]
        assert meta["policy_intent"] == "applicability"
        assert meta["policy_opening_angle"] == "apply"
        assert meta["policy_hook_anchor"] == "vector store"
        assert meta["policy_next_move_type"] == "suggest_action"
        assert meta["policy_content_id"] == "medium-abc123"

    def test_policy_hook_anchor_none_serialises_cleanly(self, _setup_tracing):
        """Policy.hook_anchor can be None (no Topic Card → no anchor)."""
        tracing.buffer_policy(
            intent="mechanism",
            opening_angle="explain",
            hook_anchor=None,
            next_move_type="explain_more",
            content_id=None,
        )
        tracing.emit_turn_trace(role="assistant", content="…")

        traces = _get_batch_calls(_setup_tracing)
        meta = traces[0]["metadata"]
        assert meta["policy_hook_anchor"] is None
        assert meta["policy_content_id"] is None

    def test_policy_buffer_cleared_after_use(self, _setup_tracing):
        tracing.buffer_policy(
            intent="comparison",
            opening_angle="compare",
            hook_anchor="A vs B",
            next_move_type="contrast",
            content_id="x",
        )
        tracing.emit_turn_trace(role="assistant", content="Turn 1")
        tracing.emit_turn_trace(role="assistant", content="Turn 2")

        traces = _get_batch_calls(_setup_tracing)
        # Second turn must not re-attach stale policy metadata.
        meta2 = traces[1]["metadata"] or {}
        assert "policy_intent" not in meta2


class TestTopicCardBuffer:
    def test_topic_meta_attached_to_assistant_turn(self, _setup_tracing):
        tracing.buffer_topic_card(content_id="medium-xyz", attrs_count=5)
        tracing.emit_turn_trace(role="user", content="what's the core idea?")
        tracing.emit_turn_trace(role="assistant", content="…")

        traces = _get_batch_calls(_setup_tracing)
        meta = traces[0]["metadata"]
        assert meta["topic_content_id"] == "medium-xyz"
        assert meta["topic_attrs_count"] == 5

    def test_topic_buffer_cleared_after_use(self, _setup_tracing):
        tracing.buffer_topic_card(content_id="x", attrs_count=3)
        tracing.emit_turn_trace(role="assistant", content="Turn 1")
        tracing.emit_turn_trace(role="assistant", content="Turn 2")

        traces = _get_batch_calls(_setup_tracing)
        meta2 = traces[1]["metadata"] or {}
        assert "topic_content_id" not in meta2
        assert "topic_attrs_count" not in meta2


class TestProfileCardBuffer:
    def test_profile_meta_attached_to_assistant_turn(self, _setup_tracing):
        tracing.buffer_profile_card(attrs_count=4, source="card")
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(role="assistant", content="hi")

        traces = _get_batch_calls(_setup_tracing)
        meta = traces[0]["metadata"]
        assert meta["profile_attrs_count"] == 4
        assert meta["profile_source"] == "card"

    def test_profile_buffer_raw_facts_fallback(self, _setup_tracing):
        """source='raw_facts' marks turns served by the deprecated path."""
        tracing.buffer_profile_card(attrs_count=2, source="raw_facts")
        tracing.emit_turn_trace(role="assistant", content="…")

        traces = _get_batch_calls(_setup_tracing)
        meta = traces[0]["metadata"]
        assert meta["profile_source"] == "raw_facts"

    def test_profile_buffer_cleared_after_use(self, _setup_tracing):
        tracing.buffer_profile_card(attrs_count=4, source="card")
        tracing.emit_turn_trace(role="assistant", content="Turn 1")
        tracing.emit_turn_trace(role="assistant", content="Turn 2")

        traces = _get_batch_calls(_setup_tracing)
        meta2 = traces[1]["metadata"] or {}
        assert "profile_attrs_count" not in meta2
        assert "profile_source" not in meta2


class TestPhase35BuffersResetOnNewSession:
    def test_set_session_id_clears_phase35_buffers(self, _setup_tracing):
        tracing.buffer_policy(
            intent="x",
            opening_angle="x",
            hook_anchor="x",
            next_move_type="x",
            content_id="x",
        )
        tracing.buffer_topic_card(content_id="x", attrs_count=1)
        tracing.buffer_profile_card(attrs_count=1, source="card")
        tracing.set_session_id("fresh")
        tracing.emit_turn_trace(role="assistant", content="hi")

        traces = _get_batch_calls(_setup_tracing)
        # Fresh session → no policy/topic/profile metadata should bleed through.
        meta = traces[0]["metadata"] or {}
        assert "policy_intent" not in meta
        assert "topic_content_id" not in meta
        assert "profile_attrs_count" not in meta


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
