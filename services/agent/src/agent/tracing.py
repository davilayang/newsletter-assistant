# src/agent/tracing.py
# Langfuse tracing via LiveKit's native OpenTelemetry integration.
#
# LiveKit automatically instruments all LLM calls, tool calls, STT, TTS,
# and session events as OTel spans. Langfuse SDK v4 registers as a span
# exporter on the shared TracerProvider.
#
# See: https://langfuse.com/integrations/frameworks/livekit
#
# Tests: tests/agent/test_tracing.py
#
# TODO: Split into tracing/ package: otel.py (OTel setup, span processor,
# span filter), conversation.py (per-turn traces, buffering, observations),
# _shared.py (shared state: session_id, langfuse_client, environment).

import logging
import os
import threading

from importlib.metadata import PackageNotFoundError, version

logger = logging.getLogger(__name__)

try:
    _app_version = version("newsletter-agent")
except PackageNotFoundError:
    _app_version = "unknown"

# TODO: Make dynamic based on device/room metadata (Phase 2).
_USER_ID = "cyyang"

# TODO: Replace module-level globals with a session-scoped dataclass
# to make concurrent sessions safe (if LiveKit ever runs multiple per worker).
# Module-level state — set during agent session lifecycle.
_session_id: str | None = None
_trace_id: str | None = None  # OTel trace ID (hex), captured from first root span
_trace_provider = None  # TracerProvider | None, set in init(), used by force_flush()
_langfuse_client = None  # Langfuse | None, set in init(), reused for score posting
_environment: str = "development"  # Langfuse environment, set in init()

# Per-session conversation state — reset in set_session_id().
_turn_counter: int = 0
_pending_user_message: str | None = None
_pending_transcript_confidence: float | None = None  # Buffered from user ChatMessage
_pending_stt_metrics: dict | None = None  # STT latency, from user ChatMessage
_pending_llm_metrics: dict | None = None  # Buffered from metrics_collected event
# Per-turn metadata buffers for the Topic Card + Profile Card injection
# layers. Set by `inject_context_for_turn`, merged into the assistant
# turn's metadata dict, cleared on emit.
_pending_topic_meta: dict | None = None
_pending_profile_meta: dict | None = None
# Composed system-message text for each per-turn injection. Concatenated into
# `session_turn_NNN.input` at assistant emit so the per-turn trace view shows
# what shaped the response without drilling into the parent observation.
_pending_topic_card_message: str | None = None
_pending_profile_card_message: str | None = None
_last_turn_trace_id: str | None = (
    None  # Trace ID of last emitted turn (for adding observations)
)
# Trace_id pre-allocation for the IN-FLIGHT turn. LiveKit emits
# `function_tools_executed` AFTER the tool body runs, so a tool that triggers
# `schedule_regeneration` (e.g. `update_profile`) reads `_last_turn_trace_id`
# BEFORE the tool_call's `_emit_turn` advances it — pinning the resulting
# regen observation to the previous turn. Fix: when the user emit fires
# (which DOES run before the tool body), pre-allocate the upcoming turn's
# trace_id. `_emit_turn` reuses it, and the snapshot helper exposed to
# background regens reads it first.
_pending_turn_trace_id: str | None = None
# trace_id -> the turn's root observation id. Children join their turn by
# explicit parent, because trace-level name/input/output are derived from the
# trace's root observation: leave a tool or sub-agent observation parentless
# and it becomes a competing root, so the turn shows up in Langfuse named
# `tool:<name>` carrying the tool's payload instead of the turn's. Session
# -scoped and cleared with the rest of the per-session state.
_turn_root_span_ids: dict[str, str] = {}
# trace_id -> the turn's root observation. Opened as soon as the turn's
# trace_id is allocated rather than at emit time, because inject-phase
# sub-agent calls create their observation BEFORE the turn is emitted and need
# something to nest under. Kept after the turn ends: a background regen can
# still attach to an earlier turn, and an ended span parents new children fine.
_turn_roots: dict[str, object] = {}
# Guards the check-then-create in `_turn_root`. `add_llm_call_observation` can
# run on the profile-regen daemon thread while the LiveKit loop emits turns;
# the GIL makes each dict operation atomic but not the lookup-create-store
# sequence, so both threads could open a root for the same trace. That yields
# two root observations for one trace -- the competing-root ambiguity this
# design exists to prevent -- and the loser is never ended.
_turn_roots_lock = threading.Lock()
# Ended roots are kept only so a late child can still nest under its turn. A
# regen attaches within a turn or two of being scheduled, so the recent ones
# are the only ones that can still be needed; keeping every turn's wrapper
# would retain its whole OTel span -- attributes, events, and the turn payload
# -- for the life of the session.
_MAX_RETAINED_TURN_ROOTS = 64
# trace_id -> the turn's name. Every observation in a turn is created under the
# same trace-level attributes; they apply only to spans created inside the
# `propagate_attributes` block and are never applied retroactively, so a child
# created outside one carries no session_id/user_id and drops out of every
# per-session aggregation.
_turn_trace_names: dict[str, str] = {}
# Per-session buffer of answer_stats dicts — populated by every ask_about_content
# call, drained by the session-end evaluator to post answer_* rates. Live-only;
# not persisted, not re-derivable offline.
_pending_answer_stats: list[dict] = []


def set_session_id(session_id: str, *, initial_turn_count: int = 0) -> None:
    """Set the session ID for OTel span tagging.

    Call this after the session_id is known (in the entrypoint, after room join).
    All subsequent OTel spans will include session.id as an attribute,
    which Langfuse uses to group traces into sessions.

    Args:
        session_id: The session identifier (typically the room name).
        initial_turn_count: Starting turn number (use len(existing_turns)
            on rejoin so turn names don't restart from 001).
    """
    global _session_id, _trace_id, _turn_counter
    global _pending_user_message, _pending_transcript_confidence
    global _pending_stt_metrics, _pending_llm_metrics
    global _pending_topic_meta, _pending_profile_meta
    global _pending_topic_card_message, _pending_profile_card_message
    global _last_turn_trace_id, _pending_turn_trace_id
    global _pending_answer_stats, _turn_root_span_ids, _turn_roots
    global _turn_trace_names
    _session_id = session_id
    _trace_id = None
    _turn_counter = initial_turn_count
    _pending_user_message = None
    _pending_transcript_confidence = None
    _pending_stt_metrics = None
    _pending_llm_metrics = None
    _pending_topic_meta = None
    _pending_profile_meta = None
    _pending_topic_card_message = None
    _pending_profile_card_message = None
    _last_turn_trace_id = None
    _pending_turn_trace_id = None
    _pending_answer_stats = []
    # Under the lock: a background regen can be inside `_turn_root` between
    # its lookup and its store when a new session starts.
    with _turn_roots_lock:
        _turn_root_span_ids = {}
        _turn_roots = {}
        _turn_trace_names = {}
    logger.debug("Tracing session_id set to %s (trace_id reset)", session_id)


def buffer_answer_stats(stats: dict, answer) -> None:
    """Buffer a per-call answer_stats dict and export its claims to Langfuse.

    `answer` is a `core.grounding.ContentAnswer` — its `claims` (text +
    cited_indices) are attached as an observation on the in-flight turn trace
    so the evidence pointers are inspectable in Langfuse without ever
    entering the voice agent's ChatContext (only `rendered_answer` does).
    """
    _pending_answer_stats.append(stats)
    claims_payload = [
        {"text": c.text, "cited_indices": c.cited_indices} for c in answer.claims
    ]
    _add_observation_to_last_turn(
        name="ask_about_content_claims",
        input_val=None,
        output_val=claims_payload,
        metadata=stats,
    )


def drain_answer_stats() -> list[dict]:
    global _pending_answer_stats
    out = _pending_answer_stats
    _pending_answer_stats = []
    return out


def get_trace_id() -> str | None:
    """Return the OTel trace ID captured from the first root span, or None."""
    return _trace_id


def snapshot_current_turn_trace_id() -> str | None:
    """Return the trace_id of the IN-FLIGHT user turn, if any.

    Prefers the pre-allocated `_pending_turn_trace_id` (set when the user
    emit fires, BEFORE LiveKit runs tool bodies) so a tool that triggers a
    background regen reads the upcoming turn's id, not the previous turn's
    `_last_turn_trace_id`. Falls back to `_last_turn_trace_id` between
    turns. See `_pending_turn_trace_id` for the LiveKit event-ordering
    rationale.
    """
    return _pending_turn_trace_id or _last_turn_trace_id


def begin_user_turn() -> None:
    """Pre-allocate the upcoming turn's trace_id at turn entry.

    `emit_turn_trace(role="user")` also pre-allocates, but it fires LATE
    in the LiveKit flow: `conversation_item_added` for the user message
    is triggered by `sess.generate_reply(user_input=…)` (text path) /
    framework-internal commit (voice path) AFTER `inject_*_for_turn`
    has already run. By that time per-turn sub-agent calls fired during
    the inject phase have already read `_last_turn_trace_id` — the
    previous turn's id.

    Call this at the very top of `on_user_turn_completed` /
    `_safe_text_input_cb` (after the /help bypass) so any per-turn
    sub-agent fired during the inject phase pins to the correct turn.
    Idempotent — second call within the same turn is a no-op.
    """
    global _pending_turn_trace_id
    if _pending_turn_trace_id is None:
        import uuid as _uuid

        _pending_turn_trace_id = _uuid.uuid4().hex


def get_langfuse_client():
    """Return the Langfuse SDK client, or None if not initialized."""
    return _langfuse_client


def get_environment() -> str:
    """Return the Langfuse environment name set at init().

    Score writes need this explicitly: the direct scores API does not inherit
    the client's environment the way the SDK's `create_score` helper did, so an
    omitted value files every score under 'default'.
    """
    return _environment


def force_flush(timeout_ms: int = 5000) -> None:
    """Flush pending spans and SDK events to Langfuse.

    Call before posting scores — BatchSpanProcessor is async, so the trace
    may not exist in Langfuse yet when scores are created.
    """
    if _trace_provider:
        _trace_provider.force_flush(timeout_ms)
    if _langfuse_client:
        _langfuse_client.flush()


def buffer_llm_metrics(
    *,
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
    ttft_ms: float | None,
    is_fallback: bool,
) -> None:
    """Buffer LLM metrics from the metrics_collected event.

    metrics_collected fires separately from conversation_item_added,
    so we buffer the latest LLM metrics and attach them to the next
    assistant turn.
    """
    global _pending_llm_metrics
    _pending_llm_metrics = {
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "is_fallback": is_fallback,
    }
    if ttft_ms is not None:
        _pending_llm_metrics["ttft_ms"] = round(ttft_ms)


def buffer_topic_card(
    *,
    content_id: str | None,
    attrs_count: int,
    composed_message: str | None = None,
) -> None:
    """Buffer Topic Card injection fields for the next assistant turn.

    `attrs_count == 0` is a valid signal — it means a Topic Card lookup ran
    but the card was empty (no content_id or no extracted attrs yet).

    `composed_message` mirrors the system message appended to the agent's
    ChatContext into `session_turn_NNN.input` so the per-turn trace view
    is a faithful summary of what shaped the response.
    """
    global _pending_topic_meta, _pending_topic_card_message
    _pending_topic_meta = {
        "topic_content_id": content_id,
        "topic_attrs_count": attrs_count,
    }
    _pending_topic_card_message = composed_message or None


def buffer_profile_card(
    *,
    attrs_count: int,
    source: str,
    composed_message: str | None = None,
) -> None:
    """Buffer Profile Card injection fields for the next assistant turn.

    `source` is either `"card"` (canonical `profile_attrs`) or `"none"`
    (no card available). Tracking this in Langfuse metadata lets the
    operator confirm at-a-glance whether the turn saw a Profile Card.

    `composed_message` mirrors the system message into the per-turn
    trace's chat-array input.
    """
    global _pending_profile_meta, _pending_profile_card_message
    _pending_profile_meta = {
        "profile_attrs_count": attrs_count,
        "profile_source": source,
    }
    _pending_profile_card_message = composed_message or None


def _build_turn_payload(
    *,
    extra_metadata: dict | None = None,
    interrupted: bool = False,
) -> tuple[object, dict | None]:
    """Snapshot the currently-buffered per-turn state into (input_val, metadata).

    Reads (does NOT clear) the seven `_pending_*` buffers populated during
    the inject phase and by `metrics_collected` events. Callers clear the
    buffers themselves — tool_call user-flush keeps topic/profile alive
    for the next assistant emit, assistant + flush_pending clear all.

    `extra_metadata` is merged FIRST so buffered fields take precedence on
    key collision (matches the pre-refactor assistant-branch ordering:
    `_format_metrics(metrics)` was the seed dict).
    """
    metadata: dict = dict(extra_metadata) if extra_metadata else {}
    if _pending_stt_metrics:
        metadata.update(_pending_stt_metrics)
    if _pending_llm_metrics:
        metadata.update(_pending_llm_metrics)
    if _pending_topic_meta:
        metadata.update(_pending_topic_meta)
    if _pending_profile_meta:
        metadata.update(_pending_profile_meta)
    if interrupted:
        metadata["interrupted"] = True
    if _pending_transcript_confidence is not None:
        metadata["transcript_confidence"] = round(_pending_transcript_confidence, 3)

    injected_system_messages: list[str] = [
        msg
        for msg in (
            _pending_topic_card_message,
            _pending_profile_card_message,
        )
        if msg
    ]
    input_val: object
    if injected_system_messages:
        chat_array: list[dict] = [
            {"role": "system", "content": msg} for msg in injected_system_messages
        ]
        if _pending_user_message is not None:
            chat_array.append({"role": "user", "content": _pending_user_message})
        input_val = chat_array
    else:
        input_val = _pending_user_message

    return input_val, metadata or None


def emit_turn_trace(
    *,
    role: str,
    content: str,
    metrics: dict | None = None,
    interrupted: bool = False,
    transcript_confidence: float | None = None,
    tool_name: str | None = None,
    tool_args: str | None = None,
    tool_result: str | None = None,
    agent: str | None = None,
) -> None:
    """Emit or update Langfuse traces for conversational turns.

    A turn starts when the user speaks and completes when the assistant
    responds. Each assistant response creates a new trace. Tool calls
    and sub-agent results are added as observations to the most recent
    turn trace via update-later (no buffering needed).

    Args:
        role: "user", "assistant", or "tool_call"
        content: The message text
        metrics: LiveKit ChatMessage.metrics dict (e2e_latency, llm_node_ttft, etc.)
        interrupted: Whether the assistant was interrupted mid-speech
        transcript_confidence: STT confidence score (0-1) for user messages
        tool_name/tool_args/tool_result: For tool_call role only
        agent: subagent that produced the turn ("coach"); None = main agent.
            Lands as trace metadata so apply threads are filterable.
    """
    global _turn_counter, _pending_user_message, _pending_llm_metrics
    global _pending_transcript_confidence, _pending_stt_metrics
    if not _langfuse_client or not _session_id:
        return

    if role == "user":
        global _pending_turn_trace_id
        # Append, don't overwrite — user may speak twice before assistant responds
        if _pending_user_message:
            _pending_user_message += f"\n{content}"
        else:
            _pending_user_message = content
            # First user message of this turn — pre-allocate the trace_id
            # if `begin_user_turn` hasn't already (in-callback entry paths
            # call it first to ensure per-turn sub-agents fired during
            # the inject phase share this id). Reusing an existing id is
            # critical: overwriting would orphan observations posted by
            # the inject phase to the pre-allocated id.
            if _pending_turn_trace_id is None:
                import uuid as _uuid

                _pending_turn_trace_id = _uuid.uuid4().hex
        # Buffer STT confidence — attached to the next assistant turn
        if transcript_confidence is not None:
            _pending_transcript_confidence = transcript_confidence
        # Same for STT latency: livekit populates transcription_delay and
        # end_of_turn_delay on the user ChatMessage only, but a turn's trace
        # is emitted when the assistant replies. Last write wins when the user
        # speaks twice before a reply — both utterances collapse into one turn
        # trace, so the delay reported is the one from the utterance that
        # ended the turn (matching `transcript_confidence` above).
        if metrics:
            stt_latency = _format_stt_metrics(metrics)
            if stt_latency:
                _pending_stt_metrics = stt_latency
        return

    if role == "tool_call" and tool_name:
        # If there's a pending user message, emit it as a turn first
        # so the tool call attaches to the correct turn. Topic / Profile
        # buffers are intentionally preserved so the assistant emit that
        # follows the tool body still carries them — operator's primary
        # diagnostic view is the assistant turn.
        if _pending_user_message:
            _turn_counter += 1
            input_val, metadata = _build_turn_payload()
            _emit_turn(input_val=input_val, output_val=None, metadata=metadata)
            _pending_user_message = None
            _pending_transcript_confidence = None
            _pending_stt_metrics = None
            _pending_llm_metrics = None
        _add_observation_to_last_turn(
            name=f"tool:{tool_name}",
            input_val=tool_args,
            output_val=tool_result,
        )
        return

    if role == "assistant":
        global _pending_topic_meta, _pending_profile_meta
        global _pending_topic_card_message, _pending_profile_card_message
        _turn_counter += 1
        seed = _format_metrics(metrics) if metrics else None
        if agent:
            seed = {**(seed or {}), "agent": agent}
        input_val, metadata = _build_turn_payload(
            extra_metadata=seed, interrupted=interrupted
        )

        _emit_turn(input_val=input_val, output_val=content, metadata=metadata)

        # Assistant emit is single-use per turn — clear every buffer so
        # the next turn starts clean. The user message is already
        # persisted to session_store; retrying on a different turn is
        # worse than losing it from one Langfuse trace.
        _pending_user_message = None
        _pending_transcript_confidence = None
        _pending_stt_metrics = None
        _pending_llm_metrics = None
        _pending_topic_meta = None
        _pending_profile_meta = None
        _pending_topic_card_message = None
        _pending_profile_card_message = None


def add_llm_call_observation(
    *,
    name: str,
    instruction: str,
    content: str,
    output: str,
    model: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    duration_ms: float = 0,
    trace_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    """Add a single-turn LLM call as an observation on a turn trace.

    Wired into `core.llm.call()` via `register_observation_sink` at
    `init()`. Shows as a nested span under the turn that triggered it.

    `trace_id`: pin the observation to a SPECIFIC turn trace,
    snapshotted at the moment the sub-agent was scheduled. When omitted,
    falls back to `_pending_turn_trace_id` (the in-flight user turn) then
    to `_last_turn_trace_id` (whatever turn was most recently emitted).
    Background regen paths (profile_processor in a daemon thread) MUST
    pass an explicit trace_id; otherwise the observation may land on a
    later turn that happened to be active when the regen completed.

    `metadata`: extra key-value pairs to merge into the span's metadata
    (e.g. `{"schema": "ProfileCardModel"}` from `call_structured`). Keys
    here can override the built-in ones if needed.

    Input is structured as the LLM message array (system + user) so
    Langfuse shows exactly what was sent to the model.
    """
    span_metadata: dict = {"model": model, "duration_ms": round(duration_ms)}
    if input_tokens is not None:
        span_metadata["input_tokens"] = input_tokens
    if output_tokens is not None:
        span_metadata["output_tokens"] = output_tokens
    if metadata:
        span_metadata.update(metadata)

    _add_observation_to_last_turn(
        name=name,
        input_val=[
            {"role": "system", "content": instruction},
            {"role": "user", "content": content},
        ],
        output_val=output,
        metadata=span_metadata,
        trace_id=trace_id,
    )


def flush_pending() -> None:
    """Emit any buffered user message at session end with buffered metadata.

    Call from the shutdown callback to avoid losing the last user message
    if the assistant never responded (e.g. disconnect). Attaches any
    buffered metadata (Topic Card, Profile Card, transcript confidence,
    LLM metrics) so the orphaned turn trace shows what the inject phase
    prepared. Clears every per-turn buffer so module-level state cannot
    leak into a subsequent session that reuses this worker.
    """
    global _turn_counter, _pending_user_message
    global _pending_transcript_confidence, _pending_stt_metrics
    global _pending_llm_metrics
    global _pending_topic_meta, _pending_profile_meta
    global _pending_topic_card_message, _pending_profile_card_message
    if not _langfuse_client or not _session_id:
        return
    if not _pending_user_message:
        return

    input_val, metadata = _build_turn_payload()
    _turn_counter += 1
    _emit_turn(input_val=input_val, output_val=None, metadata=metadata)
    _pending_user_message = None
    _pending_transcript_confidence = None
    _pending_stt_metrics = None
    _pending_llm_metrics = None
    _pending_topic_meta = None
    _pending_profile_meta = None
    _pending_topic_card_message = None
    _pending_profile_card_message = None


def _to_ms(metrics: dict, keys: tuple[str, ...]) -> dict:
    """Pick `keys` out of a LiveKit metrics dict, in ms, skipping absent ones."""
    formatted = {}
    for key in keys:
        val = metrics.get(key)
        if val is not None:
            formatted[f"{key}_ms"] = round(val * 1000)
    return formatted


def _format_metrics(metrics: dict) -> dict:
    """Format an assistant ChatMessage's metrics for Langfuse metadata."""
    return _to_ms(metrics, ("e2e_latency", "llm_node_ttft", "tts_node_ttfb"))


def _format_stt_metrics(metrics: dict) -> dict:
    """Format a user ChatMessage's STT latency for Langfuse metadata.

    Split from `_format_metrics` because livekit documents both fields as
    user-ChatMessage-only (`MetricsReport`), so reading them off the
    assistant message — where the turn trace is emitted — always yielded
    nothing.

    transcription_delay is `last_final_transcript_time - last_speaking_time`:
    end of detected speech until a final transcript exists. For a
    non-streaming STT that spans the VAD/StreamAdapter buffering plus the
    recognition round-trip, so it is the user-visible delay, not a pure
    provider-API timing. end_of_turn_delay is end of speech until the turn is
    declared over (the endpointing cost).
    """
    return _to_ms(metrics, ("transcription_delay", "end_of_turn_delay"))


def _turn_attributes(trace_id: str):
    """The trace-level attributes every observation in a turn is created under.

    Shared by the turn root and its children: these apply only to spans created
    inside the block and are never attached retroactively, so an observation
    created outside one carries no session or user and disappears from
    per-session aggregation.
    """
    from langfuse import propagate_attributes

    # Deliberately carries only values the livekit spans already set for
    # themselves (same session, user and release). `trace_name` and `tags` are
    # per-turn, and these attributes ride the OpenTelemetry context: a livekit
    # span started while this block is open inherits them and, because trace
    # fields are last-write-wins, relabels the whole voice_session pipeline
    # trace as `session_turn_NNN`. The turn trace instead takes its name from
    # its root observation, which is unambiguous now that children are nested
    # under it rather than each flagged as a root.
    return propagate_attributes(
        session_id=_session_id,
        user_id=_USER_ID,
        version=_app_version,
    )


def _turn_root(trace_id: str, name: str):
    """Return the turn's root observation, opening it if this is the first use.

    Every other observation in the turn hangs off this one. That matters
    because a trace takes its name and input/output from its single
    parentless observation: leave a tool or sub-agent observation unparented
    and it becomes a competing root, so the turn renders as `tool:<name>` or
    `llm:<caller>` carrying that call's payload instead of the turn's.

    Created inside `propagate_attributes` because trace-level fields apply
    only to spans created within the block -- they cannot be attached
    afterwards, which is also why `name` is the predicted turn name rather
    than one filled in at emit.
    """
    assert _langfuse_client is not None  # callers guard before reaching here

    with _turn_roots_lock:
        root = _turn_roots.get(trace_id)
        if root is not None:
            return root

        # Evicted, not new: `_turn_root_span_ids` is never pruned, so a
        # trace_id known there but absent from `_turn_roots` had its root
        # dropped. Opening a replacement would join the trace by
        # `trace_context` a second time -- which the SDK flags as a trace root
        # -- leaving two competing roots for Langfuse to pick between, and the
        # replacement would never be ended because its turn already emitted.
        # Dropping one late observation beats corrupting the turn it belongs to.
        if trace_id in _turn_root_span_ids:
            logger.debug(
                "Turn root for trace %s was evicted; dropping late observation",
                trace_id,
            )
            return None

        name = _turn_trace_names.setdefault(trace_id, name)
        with _turn_attributes(trace_id):
            root = _langfuse_client.start_observation(
                trace_context={"trace_id": trace_id},
                name=name,
            )
        _turn_roots[trace_id] = root
        _turn_root_span_ids[trace_id] = root.id
        while len(_turn_roots) > _MAX_RETAINED_TURN_ROOTS:
            _turn_roots.pop(next(iter(_turn_roots)))
        return root


def _next_turn_name() -> str:
    """The name the upcoming turn will be emitted under.

    `begin_user_turn` opens the root before the turn number is known, and the
    next `_emit_turn` after it is always the user emit, which takes
    `_turn_counter + 1`.
    """
    return f"session_turn_{_turn_counter + 1:03d}"


def _emit_turn(
    *,
    input_val: object,
    output_val: str | None = None,
    metadata: dict | None = None,
) -> bool:
    """Create a Langfuse trace for a single turn.

    `input_val` is `str | list[dict] | None`: bare user text for vanilla
    turns, or a chat-message array (`[{role, content}, ...]`) when a
    Topic Card or Profile Card system message should be displayed
    alongside the user message.

    Stores the trace ID in _last_turn_trace_id so subsequent tool calls
    and sub-agent results can be added as observations.

    The turn is one root observation carrying the turn's own input/output and
    metadata; the trace-level fields (session, user, release, tags, name) ride
    `propagate_attributes`, which is the only way to set them now that
    `set_trace_io` is deprecated. Trace input/output mirror this root
    observation by default, which is what the turn view needs.
    """
    global _last_turn_trace_id, _pending_turn_trace_id
    try:
        import uuid

        if not _langfuse_client:
            return False
        # Reuse the pre-allocated trace_id when `begin_user_turn` or the
        # user emit fired ahead of this _emit_turn. Otherwise allocate fresh.
        trace_id = _pending_turn_trace_id or uuid.uuid4().hex
        _pending_turn_trace_id = None
        name = f"session_turn_{_turn_counter:03d}"
        root = _turn_root(trace_id, name)
        if root is None:
            logger.warning("Turn root for %s was evicted before emit", name)
            return False
        _turn_trace_names[trace_id] = name
        root.update(  # the emit-time name supersedes the predicted one
            name=name, input=input_val, output=output_val, metadata=metadata
        )
        root.end()
        _last_turn_trace_id = trace_id
        return True
    except Exception:
        logger.warning("Failed to emit session_turn_%03d", _turn_counter, exc_info=True)
        return False


def _add_observation_to_last_turn(
    *,
    name: str,
    input_val: object,
    output_val: object,
    metadata: dict | None = None,
    trace_id: str | None = None,
) -> None:
    """Add an observation to a turn trace.

    `trace_id` pins the observation to a specific turn; when omitted,
    prefers `_pending_turn_trace_id` (the IN-FLIGHT user turn, set by
    `emit_turn_trace(role="user")` before any assistant/tool_call emit
    advances `_last_turn_trace_id`), then falls back to
    `_last_turn_trace_id`. This is critical for sub-agent calls fired
    from inside `on_user_turn_completed` / `_safe_text_input_cb` during
    the inject phase: they run BEFORE the assistant emit, so reading
    `_last_turn_trace_id` directly returns the PREVIOUS turn.

    Joins the turn by trace_id rather than by ambient OTel context: the
    background regen paths call this from a daemon thread where no span is
    current, and the turn's own root observation has usually already ended.
    """
    target_trace_id = trace_id or _pending_turn_trace_id or _last_turn_trace_id
    if not target_trace_id or not _langfuse_client:
        return
    try:
        # Opens the turn root if this child got here first (the inject-phase
        # ordering), so there is always something to nest under.
        root = _turn_root(target_trace_id, _next_turn_name())
        if root is None:
            return
        # Minted from the turn observation rather than by passing a
        # trace_context: the SDK stamps AS_ROOT on anything created with a
        # trace_context carrying a trace_id -- even alongside a parent_span_id
        # -- so joining that way would flag every child as a trace root and
        # leave Langfuse guessing which one names the trace.
        with _turn_attributes(target_trace_id):
            root.start_observation(  # type: ignore[attr-defined]
                name=name,
                input=input_val,
                output=output_val,
                metadata=metadata,
            ).end()
    except Exception:
        logger.warning("Failed to add observation %s to turn", name, exc_info=True)


_EXPORT_SPAN_NAMES = frozenset(
    {
        "agent_session",
        "agent_turn",
        "function_tool",
        "llm_node",
        "llm_request",
        "tts_node",
        "user_turn",
    }
)


def _should_export_span(span) -> bool:
    """Export only high-value spans to conserve Langfuse quota.

    Exported (the spans with actionable data):
      agent_session   → top-level session span
      agent_turn      → each spoken response (text, duration, interrupted)
      function_tool   → tool calls (save_note, fetch, etc.)
      llm_node        → LLM turn wrapper
      llm_request     → LLM generation (tokens, model, TTFT, latency)
      tts_node        → TTS wrapper (keeps one span per synthesis, not per chunk)
      user_turn       → one per user utterance; the only span carrying the STT
        model/provider (livekit sets them from the object passed as
        `AgentSession(stt=...)`), and its duration is the
        speech-start → turn-committed window. Livekit emitted this as
        `stt_node` / `stt_request` until it consolidated STT tracing here;
        matching on the old names silently exported nothing.

    Dropped (debug plumbing that burns quota):
      tts_request, tts_request_run, tts_stream_adapter, tts_fallback_adapter
      llm_request_run, llm_fallback_adapter
      agent_speaking, drain_agent_activity, start_agent_activity, on_exit
      silero (VAD), turn_detector
      sub_agent_extraction — dropped: the Langfuse-SDK observation in
        `add_llm_call_observation` carries the full input/output payload
        and is parameterized by caller (`llm:<caller_name>`), so the
        bare-attributes OTel twin was duplicating cost without adding
        signal.
    """
    from langfuse import is_langfuse_span

    # This module's own per-turn traces and observations are created through
    # the SDK, so they carry no LiveKit span name and would be dropped by the
    # allowlist below. The callback REPLACES the SDK's default filter rather
    # than composing with it, so admitting them has to be explicit.
    if is_langfuse_span(span):
        return True
    name = span.name or ""
    return name in _EXPORT_SPAN_NAMES or "gen_ai" in name


def init() -> None:
    """Configure OpenTelemetry to export LiveKit spans to Langfuse via SDK v4.

    Reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL,
    and LANGFUSE_TRACING_ENVIRONMENT from environment.
    No-op if keys are not set.

    Must be called before the agent session starts (e.g. in prewarm or entrypoint).
    """
    global _trace_provider, _langfuse_client, _environment

    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY", "")
    host = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    if not public_key or not secret_key:
        logger.info("Langfuse keys not set — tracing disabled")
        return

    try:
        from langfuse import Langfuse
        from livekit.agents.telemetry import set_tracer_provider
        from opentelemetry.sdk.trace import TracerProvider

        env = os.getenv("LANGFUSE_TRACING_ENVIRONMENT", "development")
        _environment = env

        # Set environment as OTel resource attribute — the SDK's environment param
        # only applies to SDK-created observations, not OTel-ingested LiveKit spans
        existing = os.environ.get("OTEL_RESOURCE_ATTRIBUTES", "")
        prefix = f"{existing}," if existing else ""
        os.environ["OTEL_RESOURCE_ATTRIBUTES"] = f"{prefix}langfuse.environment={env}"

        _trace_provider = TracerProvider()
        _trace_provider.add_span_processor(_SessionIdSpanProcessor())  # type: ignore[arg-type]

        _langfuse_client = Langfuse(
            public_key=public_key,
            secret_key=secret_key,
            base_url=host,
            environment=env,
            # The legacy per-turn payload set `release` on each trace itself.
            # SDK-created observations take it from the client, and
            # `propagate_attributes(version=…)` fills a different field, so
            # without this the turn traces lose the app version that the
            # Langfuse release filter reads.
            release=_app_version,
            tracer_provider=_trace_provider,
            should_export_span=_should_export_span,
        )

        set_tracer_provider(_trace_provider)

        # Also set as the global OTel TracerProvider so manual tracers
        # use the same provider.
        from opentelemetry import trace as otel_trace

        otel_trace.set_tracer_provider(_trace_provider)

        # Let background regens (profile_processor in a daemon thread)
        # snapshot the triggering turn's trace_id at schedule time. Uses
        # `snapshot_current_turn_trace_id` so the pre-allocated in-flight
        # trace_id is preferred (LiveKit fires `function_tools_executed`
        # AFTER the tool body, so reading `_last_turn_trace_id` directly
        # returns the previous turn). Wired here so `knowledge/` stays
        # free of any direct `agent/tracing` import.
        from knowledge import profile_processor, session_store

        profile_processor.register_trace_id_provider(snapshot_current_turn_trace_id)

        # Wire core.llm injection points so packages outside `agent/`
        # (knowledge.profile_processor, mcp_server.extraction_cache) can
        # invoke the same LLM primitive without importing `agent/`. The
        # chain factory itself now lives in `core.llm` and reads
        # `config/models.yaml` directly — no chain-builder registration
        # needed here.
        #
        # Why the import is deferred (not module-top):
        # 1. Optional-dep cluster — every import in this `try` block
        #    (langfuse, livekit.agents.telemetry, opentelemetry, knowledge,
        #    core.llm) is gated by the LANGFUSE_*-keys early return above.
        #    Keeping them all deferred means a non-tracing agent doesn't
        #    pay the import cost or need the packages on PYTHONPATH.
        # 2. Defensive boot — the surrounding `except Exception` catches
        #    a broken `core.llm` and degrades to "tracing disabled"
        #    instead of crashing agent startup. There is NO circular dep
        #    here; `core.llm` does not import from `agent/`.
        from core import llm as core_llm

        core_llm.register_observation_sink(add_llm_call_observation)
        core_llm.register_session_id_provider(lambda: _session_id)
        core_llm.register_llm_event_sink(session_store.append_llm_event)
        core_llm.register_core_llm_call_sink(session_store.append_core_llm_call)

        logger.info("Langfuse tracing enabled via SDK v4 — host=%s, env=%s", host, env)
    except Exception:
        logger.warning("Failed to initialize Langfuse tracing", exc_info=True)


class _SessionIdSpanProcessor:
    """Injects session.id and user.id into every OTel span and captures the root trace ID.

    The Langfuse SDK handles export, but we still need this for:
    - Capturing the OTel trace_id (used for score posting)
    - Injecting userId (hardcoded for now — Phase 2 adds device name)
    - Injecting session.id on every span (dynamic per session)
    """

    def on_start(self, span, parent_context=None):
        global _trace_id
        try:
            from langfuse import is_langfuse_span

            # This module's own turn observations must not be mistaken for the
            # LiveKit session root: `_trace_id` is the voice_session trace that
            # session-level scores attach to, and capturing it off a turn span
            # would file every post-session score on one turn. They also carry
            # their own session/user/release via propagate_attributes.
            if is_langfuse_span(span):
                return
            if span.is_recording():
                span.set_attribute("langfuse.user.id", _USER_ID)
                span.set_attribute("langfuse.release", _app_version)
                if _session_id:
                    span.set_attribute("session.id", _session_id)
                # Stamped on every livekit span, not just the root: the root
                # (`start_agent_activity` and friends) is usually dropped by
                # `_should_export_span`, so a name set only there never
                # reaches Langfuse and the trace arrives unnamed. Every span
                # asserts the same value, and no per-turn name is propagated
                # any more, so there is nothing to conflict with.
                span.set_attribute("langfuse.trace.name", "voice_session")
            # Captured from the next livekit span of any depth, root or not.
            # It must NOT be restricted to root spans: `set_session_id` clears
            # `_trace_id` a few milliseconds AFTER the pipeline root has
            # already started, and that root never starts again, so a
            # root-only rule leaves `_trace_id` None for the whole session and
            # every post-session score is dropped. All livekit spans in a
            # session share the pipeline trace, so any of them identifies it.
            scope = getattr(span.instrumentation_scope, "name", "") or ""
            if _trace_id is None and span.context and scope.startswith("livekit"):
                _trace_id = format(span.context.trace_id, "032x")
                logger.debug("Captured OTel trace_id: %s", _trace_id)
        except Exception:
            logger.debug("SpanProcessor.on_start failed", exc_info=True)

    def on_end(self, span):
        pass

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=None):
        pass
