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
_turn_counter: int = 0  # Monotonic counter for conversation observations
_environment: str = "development"  # Langfuse environment, set in init()
_pending_user_message: str | None = None  # Buffered user message awaiting reply
_conversation_trace_id: str | None = None  # SDK trace for conversation view


def set_session_id(session_id: str) -> None:
    """Set the session ID for OTel span tagging.

    Call this after the session_id is known (in the entrypoint, after room join).
    All subsequent OTel spans will include session.id as an attribute,
    which Langfuse uses to group traces into sessions.

    Also resets _trace_id so the next span captures this session's trace,
    not a stale one from a previous session in the same worker process.
    """
    global _session_id, _trace_id, _turn_counter, _pending_user_message
    global _conversation_trace_id
    _session_id = session_id
    _trace_id = None
    _turn_counter = 0
    _pending_user_message = None
    _conversation_trace_id = None
    _create_conversation_trace()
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


def _create_conversation_trace() -> None:
    """Create the conversation trace that holds all turn observations.

    Called once per session from set_session_id(). All subsequent
    emit_turn_trace() calls add observations to this trace.
    """
    global _conversation_trace_id
    if not _langfuse_client or not _session_id:
        return

    try:
        import uuid

        from datetime import datetime, timezone

        from langfuse.api.ingestion.types.ingestion_event import (
            IngestionEvent_TraceCreate,
        )
        from langfuse.api.ingestion.types.trace_body import TraceBody

        _conversation_trace_id = uuid.uuid4().hex
        now = datetime.now(tz=timezone.utc).isoformat()
        _langfuse_client.api.ingestion.batch(
            batch=[
                IngestionEvent_TraceCreate(
                    id=f"conv-{_session_id}",
                    timestamp=now,
                    body=TraceBody(
                        id=_conversation_trace_id,
                        name="conversation",
                        session_id=_session_id,
                        user_id="cyyang",
                        release=_app_version,
                        environment=_environment,
                        tags=["conversation"],
                    ),
                )
            ]
        )
        logger.debug("Created conversation trace %s", _conversation_trace_id)
    except Exception:
        logger.debug("Failed to create conversation trace", exc_info=True)


def emit_turn_trace(
    *,
    role: str,
    content: str,
    metrics: dict | None = None,
    tool_name: str | None = None,
    tool_args: str | None = None,
    tool_result: str | None = None,
) -> None:
    """Add a conversation turn as an observation on the conversation trace.

    LiveKit's OTel integration creates one trace per session with no
    conversation visibility. This adds generation observations to a
    separate conversation trace so the session view shows a scrollable
    list of turns in the left panel.

    Args:
        role: "user", "assistant", or "tool_call"
        content: The message text
        metrics: LiveKit ChatMessage.metrics dict (e2e_latency, llm_node_ttft, etc.)
        tool_name/tool_args/tool_result: For tool_call role only

    Pairing logic:
    - user message: buffered until the next assistant reply
    - assistant message: emitted with input=user, output=assistant
    - tool call: emitted immediately (input=args, output=result)
    """
    global _turn_counter, _pending_user_message
    if not _langfuse_client or not _conversation_trace_id:
        return

    if role == "user":
        _pending_user_message = content
        return

    _turn_counter += 1

    if role == "assistant":
        _add_observation(
            name="voice_turn",
            input_val=(
                {"role": "user", "content": _pending_user_message}
                if _pending_user_message
                else None
            ),
            output_val={"role": "assistant", "content": content},
            metadata=_format_metrics(metrics) if metrics else None,
        )
        _pending_user_message = None
    elif role == "tool_call" and tool_name:
        _add_observation(
            name=f"tool:{tool_name}",
            input_val=tool_args,
            output_val=tool_result,
        )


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


def _add_observation(
    *,
    name: str,
    input_val: object,
    output_val: object,
    metadata: dict | None = None,
) -> None:
    """Add a generation observation to the conversation trace."""
    try:
        import uuid

        from datetime import datetime, timezone

        from langfuse.api.ingestion.types.create_generation_body import (
            CreateGenerationBody,
        )
        from langfuse.api.ingestion.types.ingestion_event import (
            IngestionEvent_GenerationCreate,
        )

        assert _langfuse_client is not None
        now = datetime.now(tz=timezone.utc).isoformat()
        _langfuse_client.api.ingestion.batch(
            batch=[
                IngestionEvent_GenerationCreate(
                    id=f"obs-{_session_id}-{_turn_counter}",
                    timestamp=now,
                    body=CreateGenerationBody(
                        id=uuid.uuid4().hex,
                        trace_id=_conversation_trace_id,
                        name=name,
                        input=input_val,
                        output=output_val,
                        metadata=metadata,
                        environment=_environment,
                    ),
                )
            ]
        )
    except Exception:
        logger.debug("Failed to add observation #%d", _turn_counter, exc_info=True)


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
