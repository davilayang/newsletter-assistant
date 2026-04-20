# src/agent/tracing.py
# Langfuse tracing via LiveKit's native OpenTelemetry integration.
#
# LiveKit automatically instruments all LLM calls, tool calls, STT, TTS,
# and session events as OTel spans. We just configure an OTLP exporter
# that sends them to Langfuse Cloud.
#
# No manual span creation needed — LiveKit handles it all.
# See: https://docs.livekit.io/deploy/observability/data/

from __future__ import annotations

import base64
import logging
import os

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider

logger = logging.getLogger(__name__)

# Module-level state — set during agent session lifecycle.
_session_id: str | None = None
_trace_id: str | None = None  # OTel trace ID (hex), captured from first root span
_trace_provider: TracerProvider | None = None  # set in init(), used by force_flush()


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


def force_flush(timeout_ms: int = 5000) -> None:
    """Flush pending spans to Langfuse.

    Call before posting scores — BatchSpanProcessor is async, so the trace
    may not exist in Langfuse yet when scores are POSTed via REST API.
    """
    if _trace_provider:
        _trace_provider.force_flush(timeout_ms)


def init() -> None:
    """Configure OpenTelemetry to export LiveKit spans to Langfuse.

    Reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL,
    and LANGFUSE_TRACING_ENVIRONMENT from environment.
    No-op if keys are not set.

    Must be called before the agent session starts (e.g. in prewarm or entrypoint).
    """
    global _trace_provider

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

        # 0d: Set environment as OTel resource attribute for Langfuse filtering
        env = os.getenv("LANGFUSE_TRACING_ENVIRONMENT", "development")
        existing = os.environ.get("OTEL_RESOURCE_ATTRIBUTES", "")
        prefix = f"{existing}," if existing else ""
        os.environ["OTEL_RESOURCE_ATTRIBUTES"] = f"{prefix}langfuse.environment={env}"

        os.environ[
            "OTEL_EXPORTER_OTLP_ENDPOINT"
        ] = f"{host.rstrip('/')}/api/public/otel"
        # 0b: Include ingestion version header for Langfuse v4 data model
        os.environ[
            "OTEL_EXPORTER_OTLP_HEADERS"
        ] = f"Authorization=Basic {langfuse_auth},x-langfuse-ingestion-version=4"

        _trace_provider = TracerProvider()
        _trace_provider.add_span_processor(_SessionIdSpanProcessor())  # type: ignore[arg-type]
        _trace_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        set_tracer_provider(_trace_provider)

        logger.info("Langfuse tracing enabled via OTel — host=%s, env=%s", host, env)
    except Exception:
        logger.warning("Failed to initialize Langfuse tracing", exc_info=True)


class _SessionIdSpanProcessor:
    """Injects session.id and user.id into every OTel span and captures the root trace ID."""

    def on_start(self, span, parent_context=None):
        global _trace_id
        if span.is_recording():
            # 0c: Always set userId (hardcoded for now — Phase 2 adds device name)
            span.set_attribute("langfuse.user.id", "cyyang")
            if _session_id:
                span.set_attribute("session.id", _session_id)
        # Capture the trace ID from the first span we see
        if _trace_id is None and span.context:
            _trace_id = format(span.context.trace_id, "032x")
            logger.debug("Captured OTel trace_id: %s", _trace_id)

    def on_end(self, span):
        pass

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=None):
        pass
