# Tests for the Langfuse per-turn tracing state machine.
#
# Mocks _langfuse_client.start_observation() and verifies that
# emit_turn_trace, buffer_llm_metrics, flush_pending produce the
# correct observations with proper buffering and pairing.

import time

from unittest.mock import MagicMock, patch

import pytest

from agent import tracing


@pytest.fixture(autouse=True)
def _setup_tracing():
    """Set up tracing module state for each test."""
    mock_client = MagicMock()

    # Each observation gets its own mock with a distinct id. A single shared
    # return_value would make every span indistinguishable, so parent/child
    # assertions could not tell a real link from a coincidence.
    created: list[tuple[dict, MagicMock, str | None]] = []

    def _minter(parent_id: str | None):
        """Spans minted from this parent record it, so nesting is observable.

        Children are created from their parent observation rather than by
        joining the trace, so the parent link lives in the call graph, not in
        any kwarg.
        """

        def _new_span(**kwargs):
            span = MagicMock()
            span.id = f"span-{len(created)}"
            created.append((kwargs, span, parent_id))
            span.start_observation.side_effect = _minter(span.id)
            return span

        return _new_span

    mock_client.start_observation.side_effect = _minter(None)
    mock_client.created_spans = created

    with (
        patch.object(tracing, "_langfuse_client", mock_client),
        patch.object(tracing, "_environment", "testing"),
    ):
        tracing.set_session_id("test-session-001")
        yield mock_client


def _observations(mock_client: MagicMock) -> list[dict]:
    """Every observation handed to the Langfuse SDK, in creation order.

    Reports each span's FINAL state, not its state at creation: a turn's root
    observation is opened early (so children have something to nest under) and
    only named and filled in when the turn completes, so reading creation
    kwargs alone would report a half-built turn.
    """
    by_id = {
        span.id: (kwargs, parent) for kwargs, span, parent in mock_client.created_spans
    }

    def _trace_of(span_id: str | None) -> str | None:
        """Walk up to the turn root, which is the only span that joins a trace."""
        while span_id is not None:
            kwargs, parent = by_id[span_id]
            trace_id = (kwargs.get("trace_context") or {}).get("trace_id")
            if trace_id:
                return trace_id
            span_id = parent
        return None

    results = []
    for kwargs, span, parent in mock_client.created_spans:
        final = dict(kwargs)
        for update in span.update.call_args_list:
            final.update(update.kwargs)
        results.append(
            {
                "name": final.get("name"),
                "input": final.get("input"),
                "output": final.get("output"),
                "metadata": final.get("metadata"),
                "trace_id": _trace_of(span.id),
                "parent_span_id": parent,
                "span_id": span.id,
            }
        )
    return results


def _get_batch_calls(mock_client: MagicMock) -> list[dict]:
    """The per-turn traces only.

    A turn trace and a child observation are both `start_observation` calls
    now, so they are told apart by name: `_emit_turn` owns the
    `session_turn_NNN` prefix and nothing else emits it.
    """
    return [
        o for o in _observations(mock_client) if o["name"].startswith("session_turn_")
    ]


def _get_observation_calls(mock_client: MagicMock) -> list[dict]:
    """The child observations hung off a turn trace (tool calls, LLM calls)."""
    return [
        o
        for o in _observations(mock_client)
        if not o["name"].startswith("session_turn_")
    ]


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

    def test_tool_flush_attaches_buffered_metadata(self, _setup_tracing):
        """The user-only trace that the tool_call branch flushes must carry
        the metadata the inject phase prepared — same fix as v0.31.6's
        flush_pending. Topic / Profile / transcript_confidence / LLM
        metrics were all populated by the inject phase before the tool
        body fired; pre-fix the user-flush emit dropped every one of
        them. Empirically observed on live session pr-review-3db03f91
        (2026-06-01) where session_turn_002 + 004 emitted with
        metadata={} despite the inject phase having populated profile.
        """
        tracing.buffer_topic_card(
            content_id="medium-xyz",
            attrs_count=5,
            composed_message="Topic card:\n- core mechanism: X",
        )
        tracing.buffer_profile_card(
            attrs_count=4,
            source="card",
            composed_message="User profile:\n- role: engineer",
        )
        tracing.buffer_llm_metrics(
            model="llm/test",
            input_tokens=10,
            output_tokens=0,
            ttft_ms=120,
            is_fallback=False,
        )
        tracing.emit_turn_trace(
            role="user", content="fetch this", transcript_confidence=0.92
        )
        tracing.emit_turn_trace(
            role="tool_call",
            content="",
            tool_name="fetch_user_content",
            tool_args="{}",
            tool_result="result",
        )

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1
        trace = traces[0]
        # Input is chat-array because system messages were buffered.
        assert isinstance(trace["input"], list)
        roles = [m["role"] for m in trace["input"]]
        assert roles == ["system", "system", "user"]
        meta = trace["metadata"]
        assert meta["topic_content_id"] == "medium-xyz"
        assert meta["profile_attrs_count"] == 4
        assert meta["transcript_confidence"] == 0.92
        assert meta["model"] == "llm/test"

    def test_tool_flush_preserves_topic_profile_for_assistant_emit(
        self, _setup_tracing
    ):
        """Topic / Profile buffers must NOT be cleared by the tool_call
        user-flush emit — the assistant emit that follows the tool body
        is the operator's primary diagnostic view and needs to carry the
        same metadata. The tool-flush user-only trace shows it too (for
        completeness), but clearing the buffers there would regress the
        assistant turn from `profile_source: card` to no profile meta.
        """
        tracing.buffer_topic_card(
            content_id="x", attrs_count=3, composed_message="topic"
        )
        tracing.buffer_profile_card(
            attrs_count=4, source="card", composed_message="profile"
        )
        tracing.emit_turn_trace(role="user", content="fetch this")
        tracing.emit_turn_trace(
            role="tool_call",
            content="",
            tool_name="fetch_user_content",
            tool_args="{}",
            tool_result="result",
        )
        # Assistant emit immediately after — buffers should still be set.
        tracing.emit_turn_trace(role="assistant", content="Done.")

        traces = _get_batch_calls(_setup_tracing)
        # Two emits: user-flush trace, then assistant trace.
        assert len(traces) == 2
        user_trace, assistant_trace = traces
        # Both should carry topic/profile metadata.
        assert user_trace["metadata"]["topic_content_id"] == "x"
        assert user_trace["metadata"]["profile_attrs_count"] == 4
        assert assistant_trace["metadata"]["topic_content_id"] == "x"
        assert assistant_trace["metadata"]["profile_attrs_count"] == 4
        # Assistant trace input is chat-array with the same system messages.
        assert isinstance(assistant_trace["input"], list)
        assert assistant_trace["input"][0]["content"] == "topic"
        assert assistant_trace["input"][1]["content"] == "profile"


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
# Per-turn Topic / Profile Card buffering — metadata on the turn + chat array
# ---------------------------------------------------------------------------


class TestPerTurnInjectionBuffer:
    def test_bare_string_input_when_nothing_buffered(self, _setup_tracing):
        """Vanilla turns (no per-turn injection) keep the bare-string input shape."""
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(role="assistant", content="hello")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["input"] == "hi"  # not a list

    def test_topic_and_profile_appear_in_chat_array(self, _setup_tracing):
        """`session_turn_NNN.input` mirrors the per-turn shaping the LLM saw —
        Topic Card + Profile Card in append order, followed by the user message.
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
        tracing.emit_turn_trace(role="user", content="how does this work?")
        tracing.emit_turn_trace(role="assistant", content="It works by…")

        traces = _get_batch_calls(_setup_tracing)
        chat = traces[0]["input"]
        assert isinstance(chat, list)
        assert chat[0]["role"] == "system"
        assert "Topic card" in chat[0]["content"]
        assert chat[1]["role"] == "system"
        assert "User profile" in chat[1]["content"]
        assert chat[2] == {"role": "user", "content": "how does this work?"}

    def test_partial_injection_only_includes_buffered_messages(self, _setup_tracing):
        """Topic Card omitted, Profile Card present — input array skips the
        empty slot."""
        tracing.buffer_profile_card(
            attrs_count=4, source="card", composed_message="User profile:\n- role: x"
        )
        tracing.emit_turn_trace(role="user", content="why?")
        tracing.emit_turn_trace(role="assistant", content="because…")

        traces = _get_batch_calls(_setup_tracing)
        chat = traces[0]["input"]
        assert isinstance(chat, list)
        assert len(chat) == 2  # profile + user, no topic
        assert "User profile" in chat[0]["content"]
        assert chat[1]["role"] == "user"

    def test_all_buffered_messages_cleared_after_use(self, _setup_tracing):
        """Topic Card / Profile Card buffers reset after the assistant turn emits."""
        tracing.buffer_topic_card(
            content_id="x", attrs_count=1, composed_message="Topic card: x"
        )
        tracing.buffer_profile_card(
            attrs_count=1, source="card", composed_message="User profile: y"
        )
        tracing.emit_turn_trace(role="assistant", content="turn 1")
        tracing.emit_turn_trace(role="assistant", content="turn 2")

        traces = _get_batch_calls(_setup_tracing)
        # Second turn must not re-attach stale chat-array entries.
        second = traces[1]["input"]
        assert second is None or isinstance(second, str)


# ---------------------------------------------------------------------------
# Explicit trace_id override on add_llm_call_observation
# ---------------------------------------------------------------------------


class TestLLMCallObservationTraceIdOverride:
    """`add_llm_call_observation` accepts an explicit `trace_id` so the
    caller can pin the observation to the turn that triggered it, even
    when `_last_turn_trace_id` has advanced by the time the regen
    completes. Required by daemon-thread regens (profile_processor) where
    the LLM call may complete 5–30s after the originating turn."""

    def _last_observation_trace_id(self, mock_client) -> str | None:
        """The trace the most recent child observation was pinned to."""
        children = _get_observation_calls(mock_client)
        return children[-1]["trace_id"] if children else None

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
        tracing.add_llm_call_observation(
            name="llm:profile_processor",
            instruction="Canonicalise.",
            content="role: scientist",
            output="{}",
            model="llm/test",
            input_tokens=1,
            output_tokens=1,
            duration_ms=10.0,
            trace_id=triggering_trace,
        )

        # The most recent observation attaches to the SNAPSHOT trace,
        # not whatever `_last_turn_trace_id` is at execution time.
        assert self._last_observation_trace_id(_setup_tracing) == triggering_trace

    def test_default_fallback_prefers_pending_over_last_turn(self, _setup_tracing):
        """Sub-agent calls fired from inside the inject phase
        of `on_user_turn_completed` run BEFORE the assistant emit
        advances `_last_turn_trace_id`. Reading the bare global in
        those cases attributes the observation to the PREVIOUS turn.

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

        # Sub-agent call from inside the inject phase runs BEFORE any
        # assistant/tool_call emit. With the fallback fix, the
        # observation should attach to the IN-FLIGHT turn.
        tracing.add_llm_call_observation(
            name="llm:sub_agent",
            instruction="Extract.",
            content="new question",
            output="result",
            model="llm/test",
            duration_ms=5.0,
        )

        assert self._last_observation_trace_id(_setup_tracing) == in_flight

    def test_begin_user_turn_pre_allocates_before_inject_phase(self, _setup_tracing):
        """The voice + text turn-entry callbacks call `begin_user_turn`
        BEFORE the inject phase fires sub-agents. Without pre-allocation,
        any per-turn sub-agent in that phase reads stale state — there is
        no `_pending_turn_trace_id` yet (user emit fires LATER via
        `conversation_item_added`), and `_last_turn_trace_id` is the
        previous turn. Verify pre-allocation directly: `begin_user_turn`
        sets `_pending_turn_trace_id` to a fresh UUID hex, the snapshot
        helper exposes it, and a subsequent `emit_turn_trace(role="user")`
        reuses (does NOT overwrite) the pre-allocated value.
        """
        tracing.emit_turn_trace(role="user", content="prior")
        tracing.emit_turn_trace(role="assistant", content="reply")
        previous_turn = tracing._last_turn_trace_id

        tracing.begin_user_turn()
        pre_allocated = tracing._pending_turn_trace_id
        assert pre_allocated is not None
        assert pre_allocated != previous_turn
        assert tracing.snapshot_current_turn_trace_id() == pre_allocated

        tracing.emit_turn_trace(role="user", content="new question")
        assert tracing._pending_turn_trace_id == pre_allocated

    def test_begin_user_turn_is_idempotent(self, _setup_tracing):
        """Second call within the same turn must not overwrite the
        first call's allocation — otherwise a re-entrant call from
        the framework would orphan any observation already posted
        against the first id.
        """
        tracing.begin_user_turn()
        first = tracing._pending_turn_trace_id
        tracing.begin_user_turn()
        assert tracing._pending_turn_trace_id == first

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

        tracing.add_llm_call_observation(
            name="llm:sub_agent",
            instruction="Extract.",
            content="What can you do?",
            output="result",
            model="llm/test",
            duration_ms=5.0,
        )

        assert self._last_observation_trace_id(_setup_tracing) == current


# ---------------------------------------------------------------------------
# Topic Card / Profile Card metadata buffers
# ---------------------------------------------------------------------------


class TestTurnNesting:
    """Children must hang off their turn's root observation, not float loose.

    Trace-level name/input/output are derived from the trace's root
    observation now. The turn's root ends before its children are created, so
    without an explicit parent every observation is a parentless root of the
    same trace and Langfuse picks one arbitrarily -- a turn then shows up
    named `tool:<name>` carrying the tool's payload instead of the turn's.
    """

    def test_tool_observation_is_parented_to_its_turn(self, _setup_tracing):
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(
            role="tool_call",
            content="",
            tool_name="ask_about_content",
            tool_args="{}",
            tool_result="ok",
        )

        turn_root = _get_batch_calls(_setup_tracing)[-1]
        child = _get_observation_calls(_setup_tracing)[-1]
        assert child["parent_span_id"] == turn_root["span_id"]

    def test_turn_root_itself_has_no_parent(self, _setup_tracing):
        """The turn IS the trace root -- giving it a parent would bury it."""
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(role="assistant", content="hi back")
        turns = _get_batch_calls(_setup_tracing)
        assert turns[-1]["parent_span_id"] is None

    def test_inject_phase_child_parents_to_the_turn(self, _setup_tracing):
        """A sub-agent fired during the inject phase runs BEFORE the turn is
        emitted. It must still nest under that turn: left parentless it becomes
        a second root of the same trace, and Langfuse then derives the trace's
        name and input/output from whichever root it picks -- rendering the
        turn as `llm:<caller>` instead of `session_turn_NNN`."""
        tracing.begin_user_turn()
        pending = tracing.snapshot_current_turn_trace_id()
        tracing.add_llm_call_observation(
            name="llm:inject_phase",
            instruction="sys",
            content="usr",
            output="out",
            model="m",
            duration_ms=1.0,
            trace_id=pending,
        )
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(role="assistant", content="hi back")

        turn = next(
            t for t in _get_batch_calls(_setup_tracing) if t["trace_id"] == pending
        )
        child = next(
            o
            for o in _get_observation_calls(_setup_tracing)
            if o["name"] == "llm:inject_phase"
        )
        assert child["parent_span_id"] == turn["span_id"]

    def test_turn_keeps_its_own_name_and_payload(self, _setup_tracing):
        """The turn root must end up named `session_turn_NNN` carrying the
        turn's text, even when a child observation was created first."""
        tracing.begin_user_turn()
        pending = tracing.snapshot_current_turn_trace_id()
        tracing.add_llm_call_observation(
            name="llm:inject_phase",
            instruction="sys",
            content="usr",
            output="out",
            model="m",
            duration_ms=1.0,
            trace_id=pending,
        )
        tracing.emit_turn_trace(role="user", content="the user text")
        tracing.flush_pending()  # user spoke, no reply -- emits the turn

        turn = next(
            t for t in _get_batch_calls(_setup_tracing) if t["trace_id"] == pending
        )
        assert turn["name"] == "session_turn_001"
        assert turn["input"] == "the user text"

    def test_children_are_created_from_the_turn_not_by_joining_the_trace(
        self, _setup_tracing
    ):
        """Only the turn root may join the trace by `trace_context`.

        The SDK stamps AS_ROOT on every span created with a `trace_context`
        carrying a trace_id -- even one that also passes a parent_span_id. So
        children joined that way are all flagged as trace roots, Langfuse can
        no longer tell which observation the trace's name and input/output
        should come from, and it picks one. Children must instead be minted
        from the parent observation, which nests them without the flag.
        """
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(
            role="tool_call",
            content="",
            tool_name="ask_about_content",
            tool_args="{}",
            tool_result="ok",
        )

        client_made = [
            c.kwargs["name"] for c in _setup_tracing.start_observation.call_args_list
        ]
        assert client_made == ["session_turn_001"], client_made
        child = _get_observation_calls(_setup_tracing)[-1]
        assert child["name"] == "tool:ask_about_content"
        # nested under the turn, and resolving to the turn's trace through it
        assert (
            child["parent_span_id"] == _get_batch_calls(_setup_tracing)[-1]["span_id"]
        )


class TestConcurrentTurnRoot:
    """A turn may be reached from two threads at once.

    `add_llm_call_observation` runs on the profile-regen daemon thread while
    the LiveKit loop emits turns. Both open the turn root on demand, so a
    check-then-create without a lock lets both threads create one: the trace
    ends up with two root observations -- the exact ambiguity that makes
    Langfuse pick the wrong one to name the trace from -- and the loser is
    never ended.
    """

    def test_two_threads_opening_the_same_turn_get_one_root(self, _setup_tracing):
        import threading

        inside = threading.Event()
        release = threading.Event()
        original = _setup_tracing.start_observation.side_effect

        def _slow_create(**kwargs):
            # Hold the first creator inside the window so the second thread is
            # guaranteed to reach the check while the root does not yet exist.
            inside.set()
            release.wait(timeout=2)
            return original(**kwargs)

        _setup_tracing.start_observation.side_effect = _slow_create

        trace_id = "trace-shared-001"
        roots: list[object] = []

        def _open():
            roots.append(tracing._turn_root(trace_id, "session_turn_001"))

        first = threading.Thread(target=_open)
        first.start()
        assert inside.wait(timeout=2), "first creator never entered"

        second = threading.Thread(target=_open)
        second.start()
        time.sleep(0.05)  # let the second thread reach the check
        release.set()
        first.join(timeout=2)
        second.join(timeout=2)

        assert _setup_tracing.start_observation.call_count == 1
        assert roots[0] is roots[1]


class TestSessionTraceIdCapture:
    def test_sdk_spans_do_not_hijack_the_session_trace_id(self, _setup_tracing):
        """`_trace_id` is the OTel voice_session trace that session-level
        scores attach to. It must come from a LiveKit span, never from one of
        this module's own turn observations -- otherwise post-session scores
        land on a single turn instead of the session."""
        from types import SimpleNamespace

        from langfuse._client.constants import LANGFUSE_TRACER_NAME

        processor = tracing._SessionIdSpanProcessor()
        sdk_span = MagicMock()
        sdk_span.name = "session_turn_001"
        sdk_span.instrumentation_scope.name = LANGFUSE_TRACER_NAME
        sdk_span.context = SimpleNamespace(trace_id=0xABC)

        with patch.object(tracing, "_trace_id", None):
            processor.on_start(sdk_span)
            assert tracing._trace_id is None

    def test_trace_id_is_reestablished_after_the_session_reset(self):
        """`set_session_id` clears `_trace_id` AFTER the pipeline root span
        has already been seen, so a later span has to re-establish it.

        The livekit root starts once, milliseconds before `set_session_id`
        runs. If only a root span could claim `_trace_id`, it would stay None
        for the whole session and every post-session score would be dropped
        with "No OTel trace_id captured".
        """
        from types import SimpleNamespace

        processor = tracing._SessionIdSpanProcessor()

        root = MagicMock()
        root.name = "agent_session"
        root.instrumentation_scope.name = _LIVEKIT_SCOPE
        root.context = SimpleNamespace(trace_id=0xABC)
        root.parent = None

        nested = MagicMock()
        nested.name = "agent_turn"
        nested.instrumentation_scope.name = _LIVEKIT_SCOPE
        nested.context = SimpleNamespace(trace_id=0xABC)
        nested.parent = SimpleNamespace(span_id=0x1234)

        with patch.object(tracing, "_trace_id", None):
            processor.on_start(root)
            tracing.set_session_id("test-session-002")  # clears _trace_id
            assert tracing._trace_id is None
            processor.on_start(nested)
            assert tracing._trace_id == f"{0xABC:032x}"

    def test_livekit_span_still_sets_the_session_trace_id(self):
        """The negative test above passes just as well if `_trace_id` were
        never captured at all, so pin the positive case: a LiveKit span must
        still become the session trace that scores attach to."""
        from types import SimpleNamespace

        livekit_span = MagicMock()
        livekit_span.name = "agent_session"
        livekit_span.instrumentation_scope.name = _LIVEKIT_SCOPE
        livekit_span.context = SimpleNamespace(trace_id=0xABC)
        livekit_span.parent = None  # the pipeline root

        processor = tracing._SessionIdSpanProcessor()
        with patch.object(tracing, "_trace_id", None):
            processor.on_start(livekit_span)
            assert tracing._trace_id == f"{0xABC:032x}"


class TestTurnRootRetention:
    def test_retained_roots_are_bounded(self, _setup_tracing):
        """Roots outlive their turn so a late regen can still nest under it,
        but each one holds a whole OTel span -- attributes, events and the
        turn's payload -- so keeping every turn of a long session is a leak."""
        for i in range(tracing._MAX_RETAINED_TURN_ROOTS + 20):
            tracing._turn_root(f"trace-{i:04d}", f"session_turn_{i:03d}")

        assert len(tracing._turn_roots) == tracing._MAX_RETAINED_TURN_ROOTS

    def test_eviction_drops_the_oldest_turn_first(self, _setup_tracing):
        """A regen attaches within a turn or two, so the recent roots are the
        ones that can still be needed."""
        for i in range(tracing._MAX_RETAINED_TURN_ROOTS + 5):
            tracing._turn_root(f"trace-{i:04d}", f"session_turn_{i:03d}")

        assert "trace-0000" not in tracing._turn_roots
        newest = f"trace-{tracing._MAX_RETAINED_TURN_ROOTS + 4:04d}"
        assert newest in tracing._turn_roots

    def test_an_evicted_turn_is_not_reopened(self, _setup_tracing):
        """A child arriving for an evicted turn must be dropped, not reopened.

        Reopening would create a SECOND observation joined by `trace_context`
        for that trace, which the SDK flags as a trace root -- so the trace
        would have two competing roots and Langfuse would pick either one to
        take its name and input/output from. That is the ambiguity this whole
        design exists to prevent, and the reopened root is never ended
        because its turn already emitted. Losing one late sub-agent
        observation is strictly better than corrupting the turn it belongs to.
        """
        tracing._turn_root("trace-old", "session_turn_001")
        for i in range(tracing._MAX_RETAINED_TURN_ROOTS + 5):
            tracing._turn_root(f"trace-{i:04d}", f"session_turn_{i + 2:03d}")
        assert "trace-old" not in tracing._turn_roots

        assert tracing._turn_root("trace-old", "session_turn_999") is None
        joins = [
            c
            for c in _setup_tracing.start_observation.call_args_list
            if (c.kwargs.get("trace_context") or {}).get("trace_id") == "trace-old"
        ]
        assert len(joins) == 1, f"reopened the evicted turn: {len(joins)} roots"

    def test_observation_for_an_evicted_turn_is_dropped(self, _setup_tracing):
        """The public path must not emit a stray root either."""
        tracing._turn_root("trace-old", "session_turn_001")
        for i in range(tracing._MAX_RETAINED_TURN_ROOTS + 5):
            tracing._turn_root(f"trace-{i:04d}", f"session_turn_{i + 2:03d}")
        before = _setup_tracing.start_observation.call_count

        tracing.add_llm_call_observation(
            name="llm:late_regen",
            instruction="s",
            content="u",
            output="o",
            model="m",
            duration_ms=1.0,
            trace_id="trace-old",
        )
        assert _setup_tracing.start_observation.call_count == before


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
        tracing.buffer_topic_card(content_id="x", attrs_count=1)
        tracing.buffer_profile_card(attrs_count=1, source="card")
        tracing.set_session_id("fresh")
        tracing.emit_turn_trace(role="assistant", content="hi")

        traces = _get_batch_calls(_setup_tracing)
        # Fresh session → no topic/profile metadata should bleed through.
        meta = traces[0]["metadata"] or {}
        assert "topic_content_id" not in meta
        assert "profile_attrs_count" not in meta

    def test_set_session_id_clears_pending_turn_trace_id(self, _setup_tracing):
        """A pre-allocated trace_id from an aborted turn must not leak into
        the next session — otherwise the next session's first user emit
        reuses it and observations split across two unrelated session IDs.
        """
        tracing.begin_user_turn()
        assert tracing._pending_turn_trace_id is not None

        tracing.set_session_id("fresh")

        assert tracing._pending_turn_trace_id is None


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

    def test_attaches_buffered_metadata(self, _setup_tracing):
        """An orphaned final-turn trace (user message, no assistant reply)
        should still carry the metadata the inject phase prepared. Before
        the fix `flush_pending` emitted with metadata=None, dropping
        Topic Card / Profile Card / transcript confidence / LLM metrics.
        """
        tracing.buffer_topic_card(
            content_id="medium-xyz",
            attrs_count=5,
            composed_message="Topic card:\n- core mechanism: X",
        )
        tracing.buffer_profile_card(
            attrs_count=4,
            source="card",
            composed_message="User profile:\n- role: engineer",
        )
        tracing.buffer_llm_metrics(
            model="llm/test",
            input_tokens=10,
            output_tokens=0,
            ttft_ms=120,
            is_fallback=False,
        )
        tracing.emit_turn_trace(
            role="user", content="orphaned", transcript_confidence=0.91
        )
        tracing.flush_pending()

        traces = _get_batch_calls(_setup_tracing)
        assert len(traces) == 1
        trace = traces[0]
        assert trace["output"] is None
        # Input is a chat-array because system messages were buffered.
        assert isinstance(trace["input"], list)
        roles = [m["role"] for m in trace["input"]]
        assert roles == ["system", "system", "user"]
        meta = trace["metadata"]
        assert meta["topic_content_id"] == "medium-xyz"
        assert meta["profile_attrs_count"] == 4
        assert meta["transcript_confidence"] == 0.91
        assert meta["model"] == "llm/test"

    def test_clears_all_pending_buffers(self, _setup_tracing):
        """After flush every per-turn buffer must be cleared so the next
        emit on this module doesn't reuse stale state. The dangerous case
        is a worker reused for a follow-on session without an intervening
        `set_session_id` call.
        """
        tracing.buffer_topic_card(
            content_id="x", attrs_count=1, composed_message="topic"
        )
        tracing.buffer_profile_card(
            attrs_count=1, source="card", composed_message="profile"
        )
        tracing.buffer_llm_metrics(
            model="m", input_tokens=1, output_tokens=0, ttft_ms=1, is_fallback=False
        )
        tracing.emit_turn_trace(role="user", content="x", transcript_confidence=0.5)
        tracing.flush_pending()

        assert tracing._pending_user_message is None
        assert tracing._pending_transcript_confidence is None
        assert tracing._pending_llm_metrics is None
        assert tracing._pending_topic_meta is None
        assert tracing._pending_profile_meta is None
        assert tracing._pending_topic_card_message is None
        assert tracing._pending_profile_card_message is None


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


class _FakeClaim:
    def __init__(self, text: str, cited_indices: list[int]) -> None:
        self.text = text
        self.cited_indices = cited_indices


class _FakeAnswer:
    def __init__(self, claims: list[_FakeClaim]) -> None:
        self.claims = claims


class TestAnswerStatsBuffer:
    """Per-session answer_stats buffer: bridges per-call structural stats to
    the per-session score post at session end, and exports claims+indices to
    Langfuse as a trace observation."""

    def test_answer_stats_buffer_accumulates_and_drains(self, _setup_tracing):
        tracing.set_session_id("s1")
        tracing.buffer_answer_stats(
            {
                "claim_count": 2,
                "uncited_count": 0,
                "dangling_count": 0,
                "coverage": 1.0,
            },
            _FakeAnswer([_FakeClaim("a", [0]), _FakeClaim("b", [1])]),
        )
        tracing.buffer_answer_stats(
            {
                "claim_count": 1,
                "uncited_count": 1,
                "dangling_count": 0,
                "coverage": 0.0,
            },
            _FakeAnswer([_FakeClaim("c", [])]),
        )
        drained = tracing.drain_answer_stats()
        assert len(drained) == 2
        assert tracing.drain_answer_stats() == []  # drain clears
        tracing.set_session_id("s2")
        assert tracing.drain_answer_stats() == []  # reset on new session

    def test_buffer_answer_stats_exports_claims_as_observation(self, _setup_tracing):
        tracing.set_session_id("s1")
        tracing.emit_turn_trace(role="user", content="what does it say?")
        tracing.buffer_answer_stats(
            {
                "claim_count": 1,
                "uncited_count": 0,
                "dangling_count": 0,
                "coverage": 1.0,
            },
            _FakeAnswer([_FakeClaim("the article says X", [3])]),
        )

        obs = _get_observation_calls(_setup_tracing)
        claim_obs = [o for o in obs if o["name"] == "ask_about_content_claims"]
        assert len(claim_obs) == 1
        assert claim_obs[0]["output"] == [
            {"text": "the article says X", "cited_indices": [3]}
        ]
        assert claim_obs[0]["metadata"]["claim_count"] == 1


# ---------------------------------------------------------------------------
# Span export filter — which LiveKit OTel spans reach Langfuse
# ---------------------------------------------------------------------------


# The instrumenting module name livekit-agents actually registers its tracer
# under (livekit/agents/telemetry/traces.py: _DynamicTracer("livekit-agents")).
# Faking a different spelling would let a stricter scope check pass here while
# dropping every real span.
_LIVEKIT_SCOPE = "livekit-agents"


def _span_named(name: str, *, langfuse_sdk: bool = False) -> MagicMock:
    """A span with an explicit instrumentation scope.

    The scope matters: `_should_export_span` admits anything the Langfuse SDK
    itself created, so a fake whose scope is left as a bare MagicMock would
    pass the drop-assertions by accident instead of by the name rule.
    """
    from langfuse._client.constants import LANGFUSE_TRACER_NAME

    span = MagicMock()
    span.name = name
    span.instrumentation_scope.name = (
        LANGFUSE_TRACER_NAME if langfuse_sdk else _LIVEKIT_SCOPE
    )
    return span


class TestSpanExportFilter:
    def test_user_turn_span_is_exported(self):
        """`user_turn` carries the STT model/provider attributes and the
        speech-start -> turn-committed window; without it STT is untraced."""
        assert tracing._should_export_span(_span_named("user_turn")) is True

    def test_debug_plumbing_span_is_dropped(self):
        """Guards against 'fixing' a missing span by allowing everything."""
        assert tracing._should_export_span(_span_named("tts_stream_adapter")) is False

    def test_sdk_created_span_is_exported(self):
        """This module's own per-turn traces are created through the Langfuse
        SDK, so they carry no LiveKit span name. The callback REPLACES the
        SDK's default filter rather than composing with it, so without an
        explicit clause they are created, dropped before export, and logged
        nowhere above debug."""
        span = _span_named("session_turn_001", langfuse_sdk=True)
        assert tracing._should_export_span(span) is True

    def test_retired_stt_span_names_are_not_exported(self):
        """`stt_node` / `stt_request` were the STT span names in an older
        livekit-agents. Nothing emits them now, so exporting them would be
        dead config — pinned so their removal reads as deliberate."""
        assert tracing._should_export_span(_span_named("stt_node")) is False
        assert tracing._should_export_span(_span_named("stt_request")) is False


# ---------------------------------------------------------------------------
# STT latency — livekit reports transcription_delay / end_of_turn_delay on the
# USER ChatMessage only, so they must be read off the user turn and carried to
# the paired assistant trace.
# ---------------------------------------------------------------------------


class TestSttMetrics:
    def test_user_stt_latency_lands_on_the_turn_trace(self, _setup_tracing):
        tracing.emit_turn_trace(
            role="user",
            content="what does it say?",
            metrics={"transcription_delay": 0.83, "end_of_turn_delay": 1.24},
        )
        tracing.emit_turn_trace(role="assistant", content="It says X.")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[-1]["metadata"]["transcription_delay_ms"] == 830
        assert traces[-1]["metadata"]["end_of_turn_delay_ms"] == 1240

    def test_assistant_latency_metrics_still_land(self, _setup_tracing):
        """Guards the split of _format_metrics: assistant-side fields keep
        flowing from the assistant ChatMessage."""
        tracing.emit_turn_trace(role="user", content="hi")
        tracing.emit_turn_trace(
            role="assistant",
            content="hello",
            metrics={"e2e_latency": 2.5, "llm_node_ttft": 0.4, "tts_node_ttfb": 0.9},
        )

        meta = _get_batch_calls(_setup_tracing)[-1]["metadata"]
        assert meta["e2e_latency_ms"] == 2500
        assert meta["llm_node_ttft_ms"] == 400
        assert meta["tts_node_ttfb_ms"] == 900

    def test_stt_latency_does_not_leak_to_the_next_turn(self, _setup_tracing):
        tracing.emit_turn_trace(
            role="user", content="hi", metrics={"transcription_delay": 0.5}
        )
        tracing.emit_turn_trace(role="assistant", content="first")
        tracing.emit_turn_trace(role="assistant", content="second")

        second = _get_batch_calls(_setup_tracing)[-1]["metadata"] or {}
        assert "transcription_delay_ms" not in second

    def test_stt_latency_does_not_leak_across_sessions(self, _setup_tracing):
        tracing.emit_turn_trace(
            role="user", content="hi", metrics={"transcription_delay": 0.5}
        )
        tracing.set_session_id("test-session-002")
        tracing.emit_turn_trace(role="assistant", content="new session")

        meta = _get_batch_calls(_setup_tracing)[-1]["metadata"] or {}
        assert "transcription_delay_ms" not in meta

    def test_absent_stt_metrics_are_not_fabricated(self, _setup_tracing):
        tracing.emit_turn_trace(role="user", content="hi", metrics=None)
        tracing.emit_turn_trace(role="assistant", content="hello")

        meta = _get_batch_calls(_setup_tracing)[-1]["metadata"] or {}
        assert "transcription_delay_ms" not in meta
        assert "end_of_turn_delay_ms" not in meta

    def test_last_utterance_wins_when_user_speaks_twice(self, _setup_tracing):
        """Two user messages before a reply collapse into ONE turn trace, so
        only one delay can be reported: the one from the utterance that ended
        the turn. Same last-write-wins shape as transcript_confidence."""
        tracing.emit_turn_trace(
            role="user", content="m1", metrics={"transcription_delay": 0.5}
        )
        tracing.emit_turn_trace(
            role="user", content="m2", metrics={"transcription_delay": 0.9}
        )
        tracing.emit_turn_trace(role="assistant", content="reply")

        trace = _get_batch_calls(_setup_tracing)[-1]
        assert trace["input"] == "m1\nm2"
        assert trace["metadata"]["transcription_delay_ms"] == 900

    def test_stt_latency_lands_on_a_tool_flushed_turn(self, _setup_tracing):
        """A tool call before any assistant reply flushes the pending user
        message as its own turn; the STT latency must ride along and then be
        cleared, so the later assistant turn does not repeat it."""
        tracing.emit_turn_trace(
            role="user", content="fetch it", metrics={"transcription_delay": 0.7}
        )
        tracing.emit_turn_trace(
            role="tool_call",
            content=None,
            tool_name="fetch_user_content",
            tool_args="{}",
            tool_result="ok",
        )
        tracing.emit_turn_trace(role="assistant", content="done")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["metadata"]["transcription_delay_ms"] == 700
        assert "transcription_delay_ms" not in (traces[-1]["metadata"] or {})

    def test_flush_pending_carries_then_clears_stt_latency(self, _setup_tracing):
        """Session end with a user message and no reply still records the
        latency, and does not leave it buffered for the next emit."""
        tracing.emit_turn_trace(
            role="user", content="orphan", metrics={"transcription_delay": 0.6}
        )
        tracing.flush_pending()
        tracing.emit_turn_trace(role="assistant", content="later")

        traces = _get_batch_calls(_setup_tracing)
        assert traces[0]["metadata"]["transcription_delay_ms"] == 600
        assert "transcription_delay_ms" not in (traces[-1]["metadata"] or {})
