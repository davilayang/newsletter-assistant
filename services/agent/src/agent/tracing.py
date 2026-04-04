# src/agent/tracing.py
# Langfuse tracing via LiveKit's native OpenTelemetry integration.
#
# LiveKit automatically instruments all LLM calls, tool calls, STT, TTS,
# and session events as OTel spans. We just configure an OTLP exporter
# that sends them to Langfuse Cloud.
#
# No manual span creation needed — LiveKit handles it all.
# See: https://docs.livekit.io/deploy/observability/data/

import base64
import logging
import os

logger = logging.getLogger(__name__)

# Module-level session_id — set by set_session_id() when the agent session starts.
# Used by _SessionIdSpanProcessor to inject session.id into all OTel spans.
_session_id: str | None = None


def set_session_id(session_id: str) -> None:
    """Set the session ID for OTel span tagging.

    Call this after the session_id is known (in the entrypoint, after room join).
    All subsequent OTel spans will include session.id as an attribute,
    which Langfuse uses to group traces into sessions.
    """
    global _session_id
    _session_id = session_id
    logger.debug("Tracing session_id set to %s", session_id)


def init() -> None:
    """Configure OpenTelemetry to export LiveKit spans to Langfuse.

    Reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, and LANGFUSE_BASE_URL
    from environment. No-op if keys are not set.

    Must be called before the agent session starts (e.g. in prewarm or entrypoint).
    """
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY", "")
    host = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    if not public_key or not secret_key:
        logger.info("Langfuse keys not set — tracing disabled")
        return

    try:
        from livekit.agents.telemetry import set_tracer_provider
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        langfuse_auth = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()

        os.environ[
            "OTEL_EXPORTER_OTLP_ENDPOINT"
        ] = f"{host.rstrip('/')}/api/public/otel"
        os.environ[
            "OTEL_EXPORTER_OTLP_HEADERS"
        ] = f"Authorization=Basic {langfuse_auth}"

        trace_provider = TracerProvider()
        trace_provider.add_span_processor(_SessionIdSpanProcessor())
        trace_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        set_tracer_provider(trace_provider)

        logger.info("Langfuse tracing enabled via OTel — host=%s", host)
    except Exception:
        logger.warning("Failed to initialize Langfuse tracing", exc_info=True)


class _SessionIdSpanProcessor:
    """Injects session.id into every OTel span so Langfuse groups them by session."""

    def on_start(self, span, parent_context=None):
        if _session_id and span.is_recording():
            span.set_attribute("session.id", _session_id)

    def on_end(self, span):
        pass

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=None):
        pass
