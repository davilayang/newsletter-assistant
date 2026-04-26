# src/agent/tracing.py
# Langfuse tracing via LiveKit's native OpenTelemetry integration.
#
# LiveKit automatically instruments all LLM calls, tool calls, STT, TTS,
# and session events as OTel spans. Langfuse SDK v4 registers as a span
# exporter on the shared TracerProvider.
#
# See: https://langfuse.com/integrations/frameworks/livekit

import logging
import os

from importlib.metadata import PackageNotFoundError, version

logger = logging.getLogger(__name__)

try:
    _app_version = version("newsletter-agent")
except PackageNotFoundError:
    _app_version = "unknown"

# Module-level state — set during agent session lifecycle.
_session_id: str | None = None
_trace_id: str | None = None  # OTel trace ID (hex), captured from first root span
_trace_provider = None  # TracerProvider | None, set in init(), used by force_flush()
_langfuse_client = None  # Langfuse | None, set in init(), reused for score posting
_environment: str = "development"  # Langfuse environment, set in init()

# Per-session conversation state — reset in set_session_id().
_turn_counter: int = 0
_pending_user_message: str | None = None
_pending_tool_calls: list[dict] = []
_pending_llm_metrics: dict | None = None  # Buffered from metrics_collected event
_MAX_PENDING_TOOL_CALLS = 20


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
    global _pending_user_message, _pending_tool_calls, _pending_llm_metrics
    _session_id = session_id
    _trace_id = None
    _turn_counter = initial_turn_count
    _pending_user_message = None
    _pending_tool_calls = []
    _pending_llm_metrics = None
    logger.debug("Tracing session_id set to %s (trace_id reset)", session_id)


def get_trace_id() -> str | None:
    """Return the OTel trace ID captured from the first root span, or None."""
    return _trace_id


def get_langfuse_client():
    """Return the Langfuse SDK client, or None if not initialized."""
    return _langfuse_client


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
) -> None:
    """Emit a Langfuse trace for each conversational turn.

    A turn starts when the user speaks and completes when the assistant
    responds. Tool calls that happen in between are folded into the
    assistant turn's metadata.

    Each turn becomes its own trace in the Langfuse session view,
    showing input (user) and output (assistant) as a readable card.

    Args:
        role: "user", "assistant", or "tool_call"
        content: The message text
        metrics: LiveKit ChatMessage.metrics dict (e2e_latency, llm_node_ttft, etc.)
        interrupted: Whether the assistant was interrupted mid-speech
        transcript_confidence: STT confidence score (0-1) for user messages
        tool_name/tool_args/tool_result: For tool_call role only
    """
    global _turn_counter, _pending_user_message, _pending_tool_calls
    global _pending_llm_metrics
    if not _langfuse_client or not _session_id:
        return

    if role == "user":
        # Append, don't overwrite — user may speak twice before assistant responds
        if _pending_user_message:
            _pending_user_message += f"\n{content}"
        else:
            _pending_user_message = content
        return

    if role == "tool_call" and tool_name:
        # Buffer tool calls — folded into the next assistant turn's metadata
        if len(_pending_tool_calls) < _MAX_PENDING_TOOL_CALLS:
            _pending_tool_calls.append(
                {"name": tool_name, "args": tool_args, "result": tool_result}
            )
        return

    if role == "assistant":
        _turn_counter += 1
        metadata = _format_metrics(metrics) if metrics else {}
        if _pending_tool_calls:
            metadata["tool_calls"] = _pending_tool_calls
        if _pending_llm_metrics:
            metadata.update(_pending_llm_metrics)
        if interrupted:
            metadata["interrupted"] = True
        if transcript_confidence is not None:
            metadata["transcript_confidence"] = round(transcript_confidence, 3)

        success = _emit_turn(
            input_val=_pending_user_message,
            output_val=content,
            metadata=metadata or None,
        )
        if success:
            _pending_user_message = None
            _pending_tool_calls = []
            _pending_llm_metrics = None


def flush_pending() -> None:
    """Emit any buffered user message or tool calls at session end.

    Call from the shutdown callback to avoid losing the last user
    message if the assistant never responded (e.g. disconnect).
    """
    global _turn_counter, _pending_user_message, _pending_tool_calls
    if not _langfuse_client or not _session_id:
        return
    if not _pending_user_message and not _pending_tool_calls:
        return

    _turn_counter += 1
    metadata: dict = {}
    if _pending_tool_calls:
        metadata["tool_calls"] = _pending_tool_calls

    _emit_turn(
        input_val=_pending_user_message,
        output_val=None,
        metadata=metadata or None,
    )
    _pending_user_message = None
    _pending_tool_calls = []


def _format_metrics(metrics: dict) -> dict:
    """Format LiveKit ChatMessage.metrics for Langfuse metadata.

    Rounds float values to milliseconds for readability.
    """
    formatted = {}
    for key in (
        "e2e_latency",
        "llm_node_ttft",
        "tts_node_ttfb",
        "transcription_delay",
        "end_of_turn_delay",
    ):
        val = metrics.get(key)
        if val is not None:
            formatted[f"{key}_ms"] = round(val * 1000)
    return formatted


def _emit_turn(
    *,
    input_val: str | None,
    output_val: str | None,
    metadata: dict | None = None,
) -> bool:
    """Create a Langfuse trace for a single turn via the ingestion API.

    Returns True on success, False on failure (so the caller can
    decide whether to clear buffers).
    """
    try:
        import uuid

        from datetime import datetime, timezone

        from langfuse.api.ingestion.types.ingestion_event import (
            IngestionEvent_TraceCreate,
        )
        from langfuse.api.ingestion.types.trace_body import TraceBody

        assert _langfuse_client is not None
        now = datetime.now(tz=timezone.utc).isoformat()
        _langfuse_client.api.ingestion.batch(
            batch=[
                IngestionEvent_TraceCreate(
                    id=uuid.uuid4().hex,
                    timestamp=now,
                    body=TraceBody(
                        id=uuid.uuid4().hex,
                        name=f"session_turn_{_turn_counter:03d}",
                        session_id=_session_id,
                        user_id="cyyang",
                        release=_app_version,
                        environment=_environment,
                        input=input_val,
                        output=output_val,
                        metadata=metadata,
                        tags=["session_turn"],
                    ),
                )
            ]
        )
        return True
    except Exception:
        logger.debug("Failed to emit session_turn_%03d", _turn_counter, exc_info=True)
        return False


_EXPORT_SPAN_NAMES = frozenset(
    {
        "agent_session",
        "agent_turn",
        "function_tool",
        "llm_node",
        "llm_request",
        "stt_node",
        "stt_request",
        "tts_node",
        "sub_agent_extraction",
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
      stt_node/req    → speech-to-text
      tts_node        → TTS wrapper (keeps one span per synthesis, not per chunk)

    Dropped (debug plumbing that burns quota):
      tts_request, tts_request_run, tts_stream_adapter, tts_fallback_adapter
      llm_request_run, llm_fallback_adapter
      agent_speaking, drain_agent_activity, start_agent_activity, on_exit
      silero (VAD), turn_detector
    """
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
            tracer_provider=_trace_provider,
            should_export_span=_should_export_span,
        )

        set_tracer_provider(_trace_provider)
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
            if span.is_recording():
                span.set_attribute("langfuse.user.id", "cyyang")
                span.set_attribute("langfuse.release", _app_version)
                if _session_id:
                    span.set_attribute("session.id", _session_id)
            # Capture the trace ID and set trace name on the first (root) span
            if _trace_id is None and span.context:
                _trace_id = format(span.context.trace_id, "032x")
                span.set_attribute("langfuse.trace.name", "voice_session")
                logger.debug("Captured OTel trace_id: %s", _trace_id)
        except Exception:
            logger.debug("SpanProcessor.on_start failed", exc_info=True)

    def on_end(self, span):
        pass

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=None):
        pass
