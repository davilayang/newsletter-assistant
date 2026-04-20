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


def set_session_id(session_id: str) -> None:
    """Set the session ID for OTel span tagging.

    Call this after the session_id is known (in the entrypoint, after room join).
    All subsequent OTel spans will include session.id as an attribute,
    which Langfuse uses to group traces into sessions.

    Also resets _trace_id so the next span captures this session's trace,
    not a stale one from a previous session in the same worker process.
    """
    global _session_id, _trace_id
    _session_id = session_id
    _trace_id = None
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


def _should_export_span(span) -> bool:
    """Filter out internal LiveKit plumbing (VAD, audio frames).

    Only export spans from LLM/STT/TTS instrumentation scopes and
    the livekit-agents framework itself.

    Scope name mapping (add new prefixes when adding plugins):
      openai    → Ollama (OpenAI-compat), OpenAI LLM/TTS, Kokoro TTS
      groq      → Groq Whisper STT
      cartesia  → Cartesia TTS
      anthropic → Anthropic Claude (if added)
      google    → Google Gemini (if added)
      deepgram  → Deepgram STT (if added)

    Deliberately excluded (noise):
      silero         → VAD frames
      turn_detector  → turn detection
    """
    scope = getattr(span, "instrumentation_scope", None)
    scope_name = getattr(scope, "name", "") if scope else ""
    return scope_name.startswith(
        ("anthropic", "cartesia", "google", "groq", "livekit-agents", "openai")
    ) or "gen_ai" in (span.name or "")


def init() -> None:
    """Configure OpenTelemetry to export LiveKit spans to Langfuse via SDK v4.

    Reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL,
    and LANGFUSE_TRACING_ENVIRONMENT from environment.
    No-op if keys are not set.

    Must be called before the agent session starts (e.g. in prewarm or entrypoint).
    """
    global _trace_provider, _langfuse_client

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
