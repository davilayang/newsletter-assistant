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

import json
import logging
import os
import threading

from importlib.metadata import PackageNotFoundError, version

logger = logging.getLogger(__name__)

# Read/written by the cached-token rewrite in `_SessionIdSpanProcessor.on_end`.
# The `gen_ai.*` two are livekit's own constants, restated rather than imported
# so an upstream rename fails a test here instead of at runtime.
_LK_METRICS_ATTR = "lk.llm_metrics"
_OTEL_INPUT_TOKENS_ATTR = "gen_ai.usage.input_tokens"
_OTEL_INPUT_CACHED_TOKENS_ATTR = "gen_ai.usage.input_cached_tokens"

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
# trace_id -> the turn's root observation id. Never pruned, so a trace_id here
# but absent from `_turn_roots` means that turn's root was evicted.
_turn_root_span_ids: dict[str, str] = {}
# trace_id -> the turn's root observation. Every other observation in the turn
# nests under it, so a trace has exactly one root.
_turn_roots: dict[str, object] = {}
# Guards the check-then-create in `_turn_root`: the regen thread and the voice
# loop can otherwise both open a root for the same trace.
_turn_roots_lock = threading.Lock()
# Each retained root holds a whole OTel span, including the turn's payload.
_MAX_RETAINED_TURN_ROOTS = 64
# trace_id -> the turn's name.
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
    with _turn_roots_lock:  # a regen may be mid-`_turn_root`
        _turn_root_span_ids = {}
        _turn_roots = {}
        _turn_trace_names = {}
    logger.debug("Tracing session_id set to %s (trace_id reset)", session_id)


def buffer_answer_stats(stats: dict, answer) -> None:
    """Buffer a per-call answer_stats dict and export its statements to Langfuse.

    `answer` is a `core.grounding.ContentAnswer` — its `statements` (text +
    cited_indices) are attached as an observation on the in-flight turn trace
    so the evidence pointers are inspectable in Langfuse without ever
    entering the voice agent's ChatContext (only `rendered_answer` does).
    """
    _pending_answer_stats.append(stats)
    statements_payload = [
        {"text": c.text, "cited_indices": c.cited_indices} for c in answer.statements
    ]
    _add_observation_to_last_turn(
        # Renamed from `ask_about_content_claims` (2026-08-24). Traces recorded
        # before that date carry the old span label — search both when looking
        # across the cutover.
        name="ask_about_content_statements",
        input_val=None,
        output_val=statements_payload,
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
    """The Langfuse environment set at init(). The direct scores API does not
    inherit it from the client, so callers must pass it."""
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
    cached_tokens: int | None = None,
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
        # Bare name, not the `llm/<provider>/<model>` label: Langfuse matches
        # its prices on the provider's name. The label stays in metadata.
        model=model.rsplit("/", 1)[-1],
        usage_details=_usage_details(input_tokens, output_tokens, cached_tokens),
    )


def _usage_details(
    input_tokens: int | None,
    output_tokens: int | None,
    cached_tokens: int | None,
) -> dict[str, int] | None:
    """Token counts in the shape Langfuse's SDK route prices from.

    Its keys are additive — each is multiplied by its own price and summed —
    so the cached count is removed from `input`, leaving the cold remainder.
    (The OTel route subtracts for itself; see `_SessionIdSpanProcessor.on_end`.)
    An out-of-range cached count is a provider or proxy bug, and is dropped
    rather than propagated into a cost figure.
    """
    if input_tokens is None and output_tokens is None:
        return None
    usage = {"input": input_tokens or 0, "output": output_tokens or 0}
    if cached_tokens is not None and 0 <= cached_tokens <= usage["input"]:
        usage["input"] -= cached_tokens
        usage["input_cached_tokens"] = cached_tokens
    return usage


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

    # No trace_name or tags: these ride the OTel context, so a livekit span
    # opened inside this block would inherit them and rename voice_session.
    return propagate_attributes(
        session_id=_session_id,
        user_id=_USER_ID,
        version=_app_version,
    )


def _turn_root(trace_id: str, name: str):
    """Return the turn's root observation, opening it if this is the first use.

    A trace takes its name and input/output from its one parentless
    observation, so every other observation in the turn must nest under this.
    Returns None if the turn's root was already evicted.
    """
    assert _langfuse_client is not None  # callers guard before reaching here

    with _turn_roots_lock:
        root = _turn_roots.get(trace_id)
        if root is not None:
            return root

        # A replacement would be a second trace root, and never ended.
        if trace_id in _turn_root_span_ids:
            logger.debug(
                "Turn root for trace %s was evicted; dropping late observation",
                trace_id,
            )
            return None

        _turn_trace_names[trace_id] = name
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
    """The upcoming turn's name -- the root is opened before the number is
    known, and the next emit is always the user emit."""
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

    Trace input/output mirror this root observation, which the turn view needs.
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
    model: str | None = None,
    usage_details: dict[str, int] | None = None,
) -> None:
    """Add an observation to a turn trace.

    `model` + `usage_details` type the observation as a GENERATION, the only
    kind Langfuse prices; omit them and it stays an unpriced span.

    `trace_id` pins the observation to a specific turn; when omitted,
    prefers `_pending_turn_trace_id` (the IN-FLIGHT user turn, set by
    `emit_turn_trace(role="user")` before any assistant/tool_call emit
    advances `_last_turn_trace_id`), then falls back to
    `_last_turn_trace_id`. This is critical for sub-agent calls fired
    from inside `on_user_turn_completed` / `_safe_text_input_cb` during
    the inject phase: they run BEFORE the assistant emit, so reading
    `_last_turn_trace_id` directly returns the PREVIOUS turn.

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
        # Minted from the turn, not by trace_context: the SDK marks anything
        # carrying a trace_id as a trace root, even with a parent_span_id.
        priced: dict[str, object] = {}
        if usage_details is not None:
            priced = {
                "as_type": "generation",
                "model": model,
                "usage_details": usage_details,
            }
        with _turn_attributes(target_trace_id):
            root.start_observation(  # type: ignore[attr-defined]
                name=name,
                input=input_val,
                output=output_val,
                metadata=metadata,
                **priced,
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

    # This callback REPLACES the SDK's default filter, so our own SDK-created
    # observations have to be admitted explicitly or they are dropped.
    if is_langfuse_span(span):
        return True
    name = span.name or ""
    return name in _EXPORT_SPAN_NAMES or "gen_ai" in name


def _export_every_span(span) -> bool:
    """Export filter for eval runs — admit everything.

    Production's `_should_export_span` shapes Langfuse quota against a live
    voice pipeline (TTS chunks, VAD, fallback adapters). A merge-gate run emits
    none of those, and it emits a manual root span named for the probe, which
    production's allow-list would drop outright.
    ponytail: no allow-list here; add one if eval volume ever costs quota.
    """
    return True


def _configure_otel(
    *,
    environment: str,
    session_id_provider,
    trace_name_provider,
    export_filter,
) -> bool:
    """Build the TracerProvider + Langfuse exporter and install them globally.

    Shared by production `init()` and `init_for_eval()` so the two paths cannot
    drift on provider construction, export filtering, release, or environment.
    Returns False (having done nothing) when the Langfuse keys are absent.

    Callers wrap this in their own try/except — a tracing failure must degrade
    to "tracing disabled", never crash the caller.
    """
    global _trace_provider, _langfuse_client, _environment

    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY", "")
    host = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    if not public_key or not secret_key:
        logger.info("Langfuse keys not set — tracing disabled")
        return False

    from langfuse import Langfuse
    from livekit.agents.telemetry import set_tracer_provider
    from opentelemetry.sdk.trace import TracerProvider

    _environment = environment

    # Set environment as OTel resource attribute — the SDK's environment param
    # only applies to SDK-created observations, not OTel-ingested LiveKit spans
    existing = os.environ.get("OTEL_RESOURCE_ATTRIBUTES", "")
    prefix = f"{existing}," if existing else ""
    os.environ[
        "OTEL_RESOURCE_ATTRIBUTES"
    ] = f"{prefix}langfuse.environment={environment}"

    _trace_provider = TracerProvider()
    _trace_provider.add_span_processor(
        _SessionIdSpanProcessor(session_id_provider, trace_name_provider)  # type: ignore[arg-type]
    )

    _langfuse_client = Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url=host,
        environment=environment,
        # SDK observations read release from here; propagate_attributes
        # `version` fills a different field.
        release=_app_version,
        tracer_provider=_trace_provider,
        should_export_span=export_filter,
    )

    set_tracer_provider(_trace_provider)

    # Also set as the global OTel TracerProvider so manual tracers
    # use the same provider.
    from opentelemetry import trace as otel_trace

    otel_trace.set_tracer_provider(_trace_provider)

    logger.info(
        "Langfuse tracing enabled via SDK v4 — host=%s, env=%s", host, environment
    )
    return True


def init_for_eval(run_id: str, environment: str, *, trace_name_provider=None) -> None:
    """Configure tracing for an offline eval run (the merge gates).

    Deliberately narrower than `init()`: provider + exporter only. The
    `core.llm` session_store sinks production wires are skipped — an eval run
    has no real session, and `run_effects` repoints DATA_DIR to a tmp DB per
    fixture, so those sinks would write somewhere meaningless.

    `run_id` becomes the Langfuse session id, grouping one poe-task invocation
    into one session. `trace_name_provider` is supplied by the eval layer (a
    callable returning the in-flight probe's name); production's fixed
    "voice_session" would otherwise be stamped on every span.

    No-op without LANGFUSE_* keys, and best-effort throughout — tracing must
    never be able to fail a gate.
    """
    try:
        _configure_otel(
            environment=environment,
            session_id_provider=lambda: run_id,
            trace_name_provider=trace_name_provider or (lambda: None),
            export_filter=_export_every_span,
        )
    except Exception:
        logger.warning("Failed to initialize Langfuse eval tracing", exc_info=True)


def post_eval_score(*, trace_id: str, name: str, value: float) -> None:
    """Post one merge-gate score against an explicit trace id. Best-effort.

    Flushes first: `force_flush` only drains spans that have already ENDED, so
    the caller must close the probe's root span before calling this, or the
    score lands on a trace Langfuse has not ingested yet.

    The trace id is passed in rather than read from `get_trace_id()`, which is
    process-global and first-wins — every probe's score would attach to the
    first probe's trace.
    """
    if not _langfuse_client or not trace_id:
        return
    try:
        force_flush()
        # Not the SDK's `create_score`: that posts to the legacy
        # `/api/public/ingestion`, removed on 2026-11-16. The direct scores API
        # does not inherit the client's environment, so it is passed explicitly.
        _langfuse_client.api.scores.create(
            id=f"{trace_id}-{name}",
            trace_id=trace_id,
            name=name,
            value=value,
            data_type="NUMERIC",
            environment=_environment,
        )
        _langfuse_client.flush()
    except Exception:
        logger.warning("Failed to post eval score %s", name, exc_info=True)


def init() -> None:
    """Configure OpenTelemetry to export LiveKit spans to Langfuse via SDK v4.

    Reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL,
    and LANGFUSE_TRACING_ENVIRONMENT from environment.
    No-op if keys are not set.

    Must be called before the agent session starts (e.g. in prewarm or entrypoint).
    """
    try:
        if not _configure_otel(
            environment=os.getenv("LANGFUSE_TRACING_ENVIRONMENT", "development"),
            session_id_provider=lambda: _session_id,
            trace_name_provider=lambda: "voice_session",
            export_filter=_should_export_span,
        ):
            return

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
        # 1. Optional-dep cluster — every import reached from this `try` block
        #    (langfuse, livekit.agents.telemetry, opentelemetry, knowledge,
        #    core.llm) is gated by `_configure_otel`'s LANGFUSE_*-keys return
        #    above. Keeping them all deferred means a non-tracing agent doesn't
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
    except Exception:
        logger.warning("Failed to initialize Langfuse tracing", exc_info=True)


class _SessionIdSpanProcessor:
    """Injects session.id and user.id into every OTel span and captures the root trace ID.

    The Langfuse SDK handles export, but we still need this for:
    - Capturing the OTel trace_id (used for score posting)
    - Injecting userId (hardcoded for now — Phase 2 adds device name)
    - Injecting session.id on every span (dynamic per session)

    Both the session id and the trace name are supplied by the caller, because
    the two consumers differ: production groups by voice-session id under one
    fixed "voice_session" trace name, while an eval run groups by run id and
    names each trace for the probe in flight. Defaults reproduce production.
    """

    def __init__(self, session_id_provider=None, trace_name_provider=None):
        self._session_id_provider = session_id_provider or (lambda: _session_id)
        self._trace_name_provider = trace_name_provider or (lambda: "voice_session")

    def on_start(self, span, parent_context=None):
        global _trace_id
        try:
            from langfuse import is_langfuse_span

            # Stamping our own turn observations here would rename their
            # traces to voice_session; they carry their own attributes already.
            if is_langfuse_span(span):
                return
            if span.is_recording():
                span.set_attribute("langfuse.user.id", _USER_ID)
                span.set_attribute("langfuse.release", _app_version)
                if session_id := self._session_id_provider():
                    span.set_attribute("session.id", session_id)
                # On every span, not just the root: in production the root is
                # itself dropped by `_should_export_span`, so a name set there
                # never ships.
                if trace_name := self._trace_name_provider():
                    span.set_attribute("langfuse.trace.name", trace_name)
            # Any depth, not root-only: `set_session_id` clears this AFTER the
            # pipeline root has started, and that root never starts again.
            scope = getattr(span.instrumentation_scope, "name", "") or ""
            if _trace_id is None and span.context and scope.startswith("livekit"):
                _trace_id = format(span.context.trace_id, "032x")
                logger.debug("Captured OTel trace_id: %s", _trace_id)
        except Exception:
            logger.debug("SpanProcessor.on_start failed", exc_info=True)

    def on_end(self, span):
        """Lift LiveKit's prompt-cache hit count into a priceable attribute.

        `livekit-agents` sets `gen_ai.usage.input_cached_tokens` on realtime
        spans but not on the text `llm_request` one, where the count lives
        only in the `lk.llm_metrics` blob — displayed, never priced, so every
        cache hit billed at the full input rate.

        At `on_end` because the counts don't exist until the response does.
        The ReadableSpan wraps the same mutable attributes object, and this
        processor is registered before the Langfuse exporter, so the write
        is visible downstream.

        ponytail: writes `span._attributes` — `set_attribute` is closed once
        a span has ended. If OTel ever makes them immutable at end, wrap the
        SpanExporter and rebuild the ReadableSpan there instead.
        """
        try:
            attrs = getattr(span, "_attributes", None)
            if attrs is None or _LK_METRICS_ATTR not in attrs:
                return
            metrics = json.loads(attrs[_LK_METRICS_ATTR])
            cached = metrics.get("prompt_cached_tokens")
            prompt = attrs.get(_OTEL_INPUT_TOKENS_ATTR)
            if not isinstance(cached, int) or not isinstance(prompt, int):
                return
            # `input_tokens` stays at the provider's raw total — Langfuse's
            # OTel route subtracts the cached attribute out of input itself,
            # unlike its additive SDK route. Both measured, and they differ.
            if not 0 <= cached <= prompt:
                return
            attrs[_OTEL_INPUT_CACHED_TOKENS_ATTR] = cached
        except Exception:
            logger.debug("SpanProcessor.on_end failed", exc_info=True)

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=None):
        pass
