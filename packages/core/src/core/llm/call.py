# src/core/llm/call.py
# Public entry points for single-turn LLM calls.

import logging
import time

from collections.abc import Callable
from typing import TypeVar

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel

from .chains import build_sub_agent_chain
from .invoke import _emit_telemetry, _invoke_chain, _raise_all_backends_failed
from .types import ChainEntry, LLMCallResult

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


async def call(
    content: str,
    instruction: str,
    *,
    caller_name: str = "unknown",
    temperature: float = 0.3,
    max_completion_tokens: int = 1500,
    session_id: str | None = None,
    chain_builder: Callable[..., list[ChainEntry]] | None = None,
    trace_id: str | None = None,
) -> LLMCallResult:
    """Make a single-turn LLM call outside the main voice ChatContext.

    Iterates the configured backend chain (primary → fallback) until
    one succeeds. The result never enters the main agent's context.

    LLM usage is logged to `sessions.db.llm_events` with a
    `llm/<provider>/<model>` label identifying the *actual* backend
    that answered, and `is_fallback=True` if a non-primary backend won.

    `chain_builder` overrides the default (used by `intent_classifier`
    for its tighter chain). `trace_id` pins the observation to a
    specific turn — required by background daemon-thread callers
    (profile_processor) where `_last_turn_trace_id` has advanced by
    the time the regen completes.

    Raises RuntimeError if every backend fails.
    """
    logger.info(
        "llm.call: starting — %d chars content, %d chars instruction",
        len(content),
        len(instruction),
    )
    start = time.perf_counter()

    builder = chain_builder or build_sub_agent_chain
    chain = builder(
        temperature=temperature, max_completion_tokens=max_completion_tokens
    )

    messages = [
        SystemMessage(content=instruction),
        HumanMessage(content=content),
    ]

    response, model_label, is_fallback, last_exc, attempt_label = await _invoke_chain(
        chain, messages, runnable_factory=lambda entry: entry.model
    )

    if response is None:
        # Explicit guard rather than `assert` — production runs may use `-O`
        # which strips asserts, and we'd then hit `raise … from None` inside
        # `_raise_all_backends_failed` with no useful context.
        if last_exc is None:
            raise RuntimeError(
                "llm.call: unreachable — chain returned no response and no "
                "recorded exception. Backend chain may be misconfigured."
            )
        _raise_all_backends_failed(
            last_exc=last_exc,
            attempt_label=attempt_label,
            caller_name=caller_name,
            session_id=session_id,
            content_len=len(content),
            instruction_len=len(instruction),
            max_completion_tokens=max_completion_tokens,
        )

    text_content = (
        response.content if isinstance(response.content, str) else str(response.content)
    )
    result_text = text_content.strip()

    duration_ms = (time.perf_counter() - start) * 1000

    input_tokens, output_tokens = _emit_telemetry(
        caller_name=caller_name,
        instruction=instruction,
        content=content,
        output_text=result_text,
        model_label=model_label,
        is_fallback=is_fallback,
        duration_ms=duration_ms,
        raw_message=response,
        session_id=session_id,
        trace_id=trace_id,
    )

    logger.info(
        "llm.call: done — %d chars in, %d chars out, "
        "input_tokens=%s, output_tokens=%s, %.0fms",
        len(content),
        len(result_text),
        input_tokens,
        output_tokens,
        duration_ms,
    )
    return LLMCallResult(
        text=result_text,
        model=model_label,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        duration_ms=duration_ms,
    )


async def call_structured(
    content: str,
    instruction: str,
    *,
    schema: type[T],
    caller_name: str = "unknown",
    temperature: float = 0.1,
    max_completion_tokens: int = 1500,
    session_id: str | None = None,
    chain_builder: Callable[..., list[ChainEntry]] | None = None,
    trace_id: str | None = None,
) -> tuple[T, LLMCallResult]:
    """Single-turn LLM call returning a parsed pydantic model.

    Same fallback + telemetry shape as `call()`, but uses langchain's
    `with_structured_output(schema, include_raw=True)` to coerce the
    response into the supplied pydantic schema.

    Returns `(parsed_model, LLMCallResult)`. The result's `text` field
    carries the raw JSON the underlying AIMessage returned.

    Raises RuntimeError if every backend fails OR if the parsed value
    is missing (provider returned no structured payload).
    """
    logger.info(
        "llm.call_structured: starting — %d chars content, schema=%s",
        len(content),
        schema.__name__,
    )
    start = time.perf_counter()

    builder = chain_builder or build_sub_agent_chain
    chain = builder(
        temperature=temperature, max_completion_tokens=max_completion_tokens
    )

    messages = [
        SystemMessage(content=instruction),
        HumanMessage(content=content),
    ]

    def _factory(entry: ChainEntry) -> Runnable:
        return entry.model.with_structured_output(schema, include_raw=True)

    response, model_label, is_fallback, last_exc, attempt_label = await _invoke_chain(
        chain, messages, runnable_factory=_factory
    )

    if response is None:
        # Explicit guard rather than `assert` — production runs may use `-O`
        # which strips asserts, and we'd then hit `raise … from None` inside
        # `_raise_all_backends_failed` with no useful context.
        if last_exc is None:
            raise RuntimeError(
                "llm.call: unreachable — chain returned no response and no "
                "recorded exception. Backend chain may be misconfigured."
            )
        _raise_all_backends_failed(
            last_exc=last_exc,
            attempt_label=attempt_label,
            caller_name=caller_name,
            session_id=session_id,
            content_len=len(content),
            instruction_len=len(instruction),
            max_completion_tokens=max_completion_tokens,
        )

    parsed: T | None = response.get("parsed")
    raw_message: AIMessage | None = response.get("raw")
    parsing_error = response.get("parsing_error")
    if parsed is None:
        err = RuntimeError(
            f"llm.call_structured: backend returned no parsed payload for "
            f"schema {schema.__name__}"
        )
        err.add_note(
            f"llm.call_structured: caller={caller_name} "
            f"last_attempted={attempt_label}"
        )
        if parsing_error is not None:
            raise err from parsing_error
        raise err

    raw_text = ""
    if raw_message is not None:
        raw_text = (
            raw_message.content
            if isinstance(raw_message.content, str)
            else str(raw_message.content)
        )
    raw_text = raw_text.strip()

    duration_ms = (time.perf_counter() - start) * 1000

    input_tokens, output_tokens = _emit_telemetry(
        caller_name=caller_name,
        instruction=instruction,
        content=content,
        output_text=raw_text or parsed.model_dump_json(),
        model_label=model_label,
        is_fallback=is_fallback,
        duration_ms=duration_ms,
        raw_message=raw_message,
        session_id=session_id,
        trace_id=trace_id,
        extra_observation_metadata={"schema": schema.__name__},
    )

    logger.info(
        "llm.call_structured: done — schema=%s, input_tokens=%s, "
        "output_tokens=%s, %.0fms",
        schema.__name__,
        input_tokens,
        output_tokens,
        duration_ms,
    )

    result = LLMCallResult(
        text=raw_text,
        model=model_label,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        duration_ms=duration_ms,
    )
    return parsed, result
