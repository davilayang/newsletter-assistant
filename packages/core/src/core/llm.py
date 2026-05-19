# src/core/llm.py
# Single-turn LLM calls outside the main voice ChatContext.
#
# Owns: call() — system + user → response, with primary→fallback chain
# iteration and telemetry. Used by content extraction, classifiers, and
# background regeneration jobs across agent/, knowledge/, and mcp/.
#
# Stays free of any direct agent/ dependency. Three injection points let
# `agent.tracing.init()` wire the Langfuse observation sink, session-id
# provider, and default chain builder at boot.

import asyncio
import logging
import time

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from livekit.agents import llm

logger = logging.getLogger(__name__)


@dataclass
class LLMCallResult:
    """Result from a single-turn LLM call, carrying text and metrics."""

    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: float

    def metrics_suffix(self) -> str:
        """Format metrics as a compact string for embedding in tool results."""
        parts = [f"model={self.model}"]
        if self.input_tokens is not None:
            parts.append(f"in={self.input_tokens}")
        if self.output_tokens is not None:
            parts.append(f"out={self.output_tokens}")
        parts.append(f"ms={self.duration_ms:.0f}")
        return f"[llm: {', '.join(parts)}]"


_observation_sink: Callable[..., None] | None = None
_session_id_provider: Callable[[], str | None] | None = None
_chain_builder: Callable[..., list[Any]] | None = None
_llm_event_sink: Callable[..., None] | None = None


def register_observation_sink(fn: Callable[..., None] | None) -> None:
    """Register a function that records an LLM-call observation on the
    current turn trace. Signature matches `agent.tracing.add_llm_call_observation`.
    When unset, observations are silently dropped.
    """
    global _observation_sink
    _observation_sink = fn


def register_session_id_provider(fn: Callable[[], str | None] | None) -> None:
    """Register a callable that returns the active session id (or None).
    Used as a fallback when the caller doesn't pass `session_id` explicitly.
    """
    global _session_id_provider
    _session_id_provider = fn


def register_chain_builder(fn: Callable[..., list[Any]] | None) -> None:
    """Register the default LLM-chain factory. Each entry in the returned
    list must expose a livekit `.chat()` interface plus `_label` and
    `_attempt_timeout` attributes (today this means objects produced by
    `agent.model_factory.build_sub_agent_chain`).
    Callers can still override per-call via the `chain_builder` kwarg.
    """
    global _chain_builder
    _chain_builder = fn


def register_llm_event_sink(fn: Callable[..., None] | None) -> None:
    """Register a function that persists an LLM-usage event (typically
    `knowledge.session_store.append_llm_event`). Decoupled via injection
    so `core` doesn't import `knowledge` — that would close a circular
    workspace dependency since `knowledge` already depends on `core`.
    When unset, events are silently dropped.
    """
    global _llm_event_sink
    _llm_event_sink = fn


async def call(
    content: str,
    instruction: str,
    *,
    caller_name: str = "unknown",
    temperature: float = 0.3,
    max_completion_tokens: int = 1500,
    session_id: str | None = None,
    chain_builder: Callable[..., list[Any]] | None = None,
    trace_id: str | None = None,
) -> LLMCallResult:
    """Make a single-turn LLM call outside the main voice ChatContext.

    Builds a fresh ChatContext with `instruction` as system message and
    `content` as user message, iterates the configured backend chain
    (primary → fallback) until one succeeds. The result never enters
    the main agent's context — this is for ad-hoc tasks (extraction,
    classification, background regen, summarisation).

    LLM usage is logged to the llm_events table (sessions.db) with a
    ``llm/<provider>/<model>`` label identifying the *actual* backend
    that answered, and ``is_fallback=True`` if a non-primary backend won.

    Args:
        content: The text to process (article, transcript, etc.).
        instruction: System prompt for the LLM.
        temperature: LLM sampling temperature. Lower = more factual.
        max_completion_tokens: Max output tokens for the response.
        session_id: Session to log LLM event against. Falls back to the
            registered session-id provider, then to "unknown".
        chain_builder: Override the registered default chain factory
            for this call (used by intent_classifier's tighter chain).
        trace_id: Pin the observation to a specific turn trace.
            Background regen callers (e.g. profile_processor in a daemon
            thread) should snapshot the triggering turn's trace_id at
            schedule time and pass it here. Omit for live in-loop
            callers.

    Returns:
        LLMCallResult with the response text and metrics.

    Raises:
        RuntimeError: if no chain builder has been registered AND no
            `chain_builder` kwarg was provided.
    """
    logger.info(
        "llm.call: starting — %d chars content, %d chars instruction",
        len(content),
        len(instruction),
    )
    start = time.perf_counter()

    chat_ctx = llm.ChatContext()
    chat_ctx.add_message(role="system", content=instruction)
    chat_ctx.add_message(role="user", content=content)

    builder = chain_builder or _chain_builder
    if builder is None:
        raise RuntimeError(
            "llm.call: no chain builder registered. Call "
            "core.llm.register_chain_builder(...) at boot (typically "
            "from agent.tracing.init()) or pass `chain_builder=` "
            "explicitly."
        )
    chain = builder(
        temperature=temperature, max_completion_tokens=max_completion_tokens
    )

    response = None
    model_label = "llm/unknown"
    is_fallback = False
    last_exc: Exception | None = None
    attempt_label = "llm/unknown"

    for idx, llm_instance in enumerate(chain):
        attempt_label = f"llm/{getattr(llm_instance, '_label', 'unknown')}"
        timeout_s = float(llm_instance._attempt_timeout)  # type: ignore[attr-defined]
        stream = llm_instance.chat(chat_ctx=chat_ctx)
        try:
            response = await asyncio.wait_for(stream.collect(), timeout=timeout_s)
            model_label = attempt_label
            is_fallback = idx > 0
            if is_fallback:
                logger.info(
                    "llm.call: %s used after %d primary failure(s)",
                    attempt_label,
                    idx,
                )
            break
        except asyncio.TimeoutError as exc:
            last_exc = exc
            logger.warning(
                "llm.call: %s timed out after %.0fs",
                attempt_label,
                timeout_s,
            )
            # Release the cancelled stream's connection.
            # wait_for cancels the task internally (CancelledError), then
            # re-raises TimeoutError to us. aclose() awaits _metrics_task,
            # which is already in a cancelled state, so it always raises
            # CancelledError here — not TimeoutError. Expected; swallow it.
            try:
                await stream.aclose()
            except (Exception, asyncio.CancelledError) as close_exc:
                logger.warning(
                    "llm.call: %s stream cleanup raised %s after %.0fs timeout (expected)",
                    attempt_label,
                    type(close_exc).__name__,
                    timeout_s,
                )
        # CancelledError is intentionally NOT caught — caller cancellation
        # (e.g. user interrupts the agent mid-fetch) aborts the chain
        # immediately rather than trying every backend.
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "llm.call: %s failed: %s",
                attempt_label,
                exc,
                exc_info=True,
            )

    if response is None:
        # Every backend failed; wrap the last failure in a stable type so
        # callers can `except RuntimeError` instead of pattern-matching
        # against whichever upstream type (TimeoutError, httpx.HTTPError…)
        # the final backend produced. Original exception is on __cause__.
        assert last_exc is not None  # chain builder guarantees non-empty
        resolved_for_note = session_id or (
            _session_id_provider() if _session_id_provider else None
        )
        note_session = resolved_for_note or "unknown"
        err = RuntimeError("llm.call: all backends failed")
        err.add_note(
            f"llm.call: caller={caller_name} session={note_session} "
            f"last_attempted={attempt_label}"
        )
        err.add_note(
            f"llm.call: content_len={len(content)} "
            f"instruction_len={len(instruction)} "
            f"max_completion_tokens={max_completion_tokens}"
        )
        raise err from last_exc

    result = (response.text or "").strip()

    duration_ms = (time.perf_counter() - start) * 1000

    usage = response.usage
    input_tokens = usage.prompt_tokens if usage else None
    output_tokens = usage.completion_tokens if usage else None

    # Log to sessions.db — prefer explicit session_id, fall back to the
    # registered session-id provider.
    resolved_session_id = session_id or (
        _session_id_provider() if _session_id_provider else None
    )

    if resolved_session_id and _llm_event_sink is not None:
        _llm_event_sink(
            session_id=resolved_session_id,
            model_label=model_label,
            is_fallback=is_fallback,
            ttft_ms=None,
            total_ms=duration_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    # Emit observation on the current turn trace. When the caller
    # supplied an explicit `trace_id`, pin to that turn instead —
    # required for daemon-thread regens where `_last_turn_trace_id` has
    # advanced past the triggering turn by the time the regen completes.
    if _observation_sink is not None:
        _observation_sink(
            name=f"llm:{caller_name}",
            instruction=instruction,
            content=content,
            output=result,
            model=model_label,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            duration_ms=duration_ms,
            trace_id=trace_id,
        )

    logger.info(
        "llm.call: done — %d chars in, %d chars out, "
        "input_tokens=%s, output_tokens=%s, %.0fms",
        len(content),
        len(result),
        input_tokens,
        output_tokens,
        duration_ms,
    )
    return LLMCallResult(
        text=result,
        model=model_label,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        duration_ms=duration_ms,
    )
