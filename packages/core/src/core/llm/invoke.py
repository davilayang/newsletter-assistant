# src/core/llm/invoke.py
# Internal helpers shared by call() and call_structured(): the chain
# iteration loop, the all-backends-failed wrap, and the telemetry sink
# dispatch. Reads injection-point sinks from `state` so live agent
# wiring (observation sink, llm-event sink) flows through automatically.

import asyncio
import logging

from collections.abc import Callable
from typing import Any, NamedTuple

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import Runnable

from . import state
from .types import ChainEntry

logger = logging.getLogger(__name__)


class InvokeResult(NamedTuple):
    """Result of chain iteration. `response` is None when every backend failed."""

    response: Any
    model_label: str
    is_fallback: bool
    last_exc: Exception | None
    attempt_label: str


async def _invoke_chain(
    chain: list[ChainEntry],
    messages: list[BaseMessage],
    *,
    runnable_factory: Callable[[ChainEntry], Runnable],
) -> InvokeResult:
    """Iterate primary→fallback chain until one succeeds.

    `runnable_factory` is `lambda e: e.model` for plain `call`, or wraps
    in `.with_structured_output(schema, include_raw=True)` for
    `call_structured` (returns a dict with `parsed` / `raw` / `parsing_error`).
    """
    if not chain:
        raise RuntimeError(
            "llm.call: chain builder returned an empty chain — no backends "
            "to try. Check config/models.yaml has the relevant *_primary "
            "or *_fallback keys."
        )

    response: Any = None
    model_label = "llm/unknown"
    is_fallback = False
    last_exc: Exception | None = None
    attempt_label = "llm/unknown"

    for idx, entry in enumerate(chain):
        attempt_label = f"llm/{entry.label}"
        try:
            runnable = runnable_factory(entry)
            response = await asyncio.wait_for(
                runnable.ainvoke(messages), timeout=entry.attempt_timeout
            )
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
                entry.attempt_timeout,
            )
        # CancelledError is intentionally NOT caught — caller cancellation
        # (e.g. user interrupts the agent mid-fetch) aborts the chain
        # immediately rather than trying every backend.
        except Exception as exc:
            last_exc = exc
            logger.warning("llm.call: %s failed: %s", attempt_label, exc, exc_info=True)

    return InvokeResult(response, model_label, is_fallback, last_exc, attempt_label)


def _raise_all_backends_failed(
    *,
    last_exc: Exception,
    attempt_label: str,
    caller_name: str,
    session_id: str | None,
    content_len: int,
    instruction_len: int,
    max_completion_tokens: int,
) -> None:
    """Wrap the final backend's failure as RuntimeError with PEP-678 notes."""
    resolved_for_note = session_id or state.get_session_id()
    note_session = resolved_for_note or "unknown"
    err = RuntimeError("llm.call: all backends failed")
    err.add_note(
        f"llm.call: caller={caller_name} session={note_session} "
        f"last_attempted={attempt_label}"
    )
    err.add_note(
        f"llm.call: content_len={content_len} "
        f"instruction_len={instruction_len} "
        f"max_completion_tokens={max_completion_tokens}"
    )
    raise err from last_exc


def _emit_telemetry(
    *,
    caller_name: str,
    instruction: str,
    content: str,
    output_text: str,
    model_label: str,
    is_fallback: bool,
    duration_ms: float,
    raw_message: AIMessage | None,
    session_id: str | None,
    trace_id: str | None,
    extra_observation_metadata: dict[str, Any] | None = None,
) -> tuple[int | None, int | None]:
    """Extract usage, write llm_event row, emit observation. Returns
    `(input_tokens, output_tokens)` for the caller's LLMCallResult.

    Cached-input tokens (langchain's
    `usage_metadata.input_token_details.cache_read`, populated by both
    OpenAI prefix cache and Anthropic explicit cache_control) reach the
    observation twice, for two jobs: as the `cached_tokens` argument, which
    the tracing layer turns into priced usage, and as `cached_tokens` +
    `cache_hit_pct` in metadata, the warm-vs-cold dashboard signal.
    """
    usage = getattr(raw_message, "usage_metadata", None) or {}
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    cached_tokens = (usage.get("input_token_details") or {}).get("cache_read")

    resolved_session_id = session_id or state.get_session_id()

    llm_event_sink = state.get_llm_event_sink()
    if resolved_session_id and llm_event_sink is not None:
        llm_event_sink(
            session_id=resolved_session_id,
            model_label=model_label,
            is_fallback=is_fallback,
            ttft_ms=None,
            total_ms=duration_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    core_llm_call_sink = state.get_core_llm_call_sink()
    if resolved_session_id and core_llm_call_sink is not None:
        import hashlib

        extra = extra_observation_metadata or {}
        generation_hash = hashlib.sha256(
            (instruction + content).encode("utf-8")
        ).hexdigest()[:16]
        core_llm_call_sink(
            session_id=resolved_session_id,
            caller_name=caller_name,
            instruction=instruction,
            content=content,
            output=output_text,
            model_label=model_label,
            is_fallback=is_fallback,
            schema_name=extra.get("schema"),
            prompt_label=extra.get("prompt_label"),
            duration_ms=duration_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            generation_hash=generation_hash,
        )

    observation_sink = state.get_observation_sink()
    if observation_sink is not None:
        obs_metadata: dict[str, Any] = dict(extra_observation_metadata or {})
        if cached_tokens is not None:
            obs_metadata["cached_tokens"] = cached_tokens
            # Bounds guard: real providers always emit 0 ≤ cache_read ≤
            # input_tokens. Anything outside that range is a proxy / mock /
            # provider bug; omit the percentage so a clearly-broken signal
            # surfaces as a missing key rather than a silent >100% reading
            # in the dashboard.
            if input_tokens and 0 <= cached_tokens <= input_tokens:
                obs_metadata["cache_hit_pct"] = round(
                    100 * cached_tokens / input_tokens, 1
                )
        observation_sink(
            name=f"llm:{caller_name}",
            instruction=instruction,
            content=content,
            output=output_text,
            model=model_label,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            duration_ms=duration_ms,
            trace_id=trace_id,
            metadata=obs_metadata or None,
        )

    return input_tokens, output_tokens
