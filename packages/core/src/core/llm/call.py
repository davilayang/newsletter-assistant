# src/core/llm/call.py
# Public entry points for single-turn LLM calls.

import logging
import time

from typing import Any, Protocol, TypeVar

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel

from .chains import build_sub_agent_chain
from .invoke import _emit_telemetry, _invoke_chain, _raise_all_backends_failed
from .types import ChainEntry, LLMCallResult

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


# Stable preamble — the cacheable prefix shared across every sub-agent
# caller in the project (extraction, ask_about_content, intent_classifier,
# profile_processor, summarize). OpenAI's prompt cache fires on identical
# prefixes ≥ 1024 tokens; the preamble + a same-article content body becomes
# the prefix that hits cache across `extract_content` → repeated
# `ask_about_content` calls within a session.
#
# WARNING: editing this string busts every prod prompt-cache entry for
# sub-agent calls. Treat as a versioned contract. The pinned-snapshot test
# in tests/core/test_llm.py is the guard.
#
# Anthropic / Claude migration. Anthropic uses EXPLICIT cache_control
# breakpoints (vs OpenAI's implicit prefix cache). The three-message shape
# below is already the right substrate — only `additional_kwargs` change:
#
#     SystemMessage(content=_SUB_AGENT_ROLE_PREAMBLE,
#                   additional_kwargs={"cache_control": {"type": "ephemeral"}})  # BP1
#     HumanMessage(content=content,
#                  additional_kwargs={"cache_control": {"type": "ephemeral"}})   # BP2
#     HumanMessage(content=_INSTRUCTION_REFERENCE_PREFIX + instruction)          # tail, uncached
#
# Anthropic allows up to 4 breakpoints; we use 2 (preamble end + content end).
# Cache TTL is 5 minutes (OpenAI 5-10 min); first-write costs +25% / hits get
# 90% discount (OpenAI 50% discount, no write penalty). Pricing differs but
# the message shape does NOT — the migration is a per-provider dispatch in
# `_build_messages`, not a structural change.
_SUB_AGENT_ROLE_PREAMBLE = (
    "You are a sub-agent for a voice-first reading assistant. "
    "You will receive a piece of content in a user message followed "
    "by an instruction in the next user message. Follow the instruction "
    "exactly using only the content provided."
)

_INSTRUCTION_REFERENCE_PREFIX = (
    "Use the content in the prior user message to follow these instructions.\n\n"
)


def _build_messages(content: str, instruction: str) -> list[BaseMessage]:
    """Build the three-message cacheable shape used by call/call_structured.

    Order: stable role preamble (cacheable) → content (cacheable per article)
    → per-call instruction with a reference prepend. See docstring on
    `_SUB_AGENT_ROLE_PREAMBLE`.
    """
    return [
        SystemMessage(content=_SUB_AGENT_ROLE_PREAMBLE),
        HumanMessage(content=content),
        HumanMessage(content=_INSTRUCTION_REFERENCE_PREFIX + instruction),
    ]


class ChainBuilder(Protocol):
    """Callable that builds a primary→fallback chain. Production builders
    are `build_sub_agent_chain` and `build_intent_classifier_chain`; tests
    pass a stub matching the same shape."""

    def __call__(
        self, *, temperature: float, max_completion_tokens: int
    ) -> list[ChainEntry]:
        ...


def _extract_text(content: Any) -> str:
    """Pull plain text out of an AIMessage.content payload.

    `content` is a `str` for plain responses; some langchain backends emit
    multimodal lists (`list[str | dict]` with `{"type": "text", "text": …}`
    blocks). Joins all text-typed blocks; raises when there's nothing
    usable so a downstream caller doesn't silently work on a repr string.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text", "")
                if isinstance(text, str):
                    parts.append(text)
        if parts:
            return "\n".join(parts)
        raise RuntimeError(
            "llm.call: response.content is a list with no text blocks "
            "(multimodal payload without textual content)"
        )
    raise RuntimeError(
        f"llm.call: unexpected response.content type: {type(content).__name__}"
    )


async def call(
    content: str,
    instruction: str,
    *,
    caller_name: str = "unknown",
    temperature: float = 0.3,
    max_completion_tokens: int = 1500,
    session_id: str | None = None,
    chain_builder: ChainBuilder | None = None,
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

    messages = _build_messages(content, instruction)

    response, model_label, is_fallback, last_exc, attempt_label = await _invoke_chain(
        chain, messages, runnable_factory=lambda entry: entry.model
    )

    if response is None:
        if last_exc is None:
            raise RuntimeError(
                "llm.call: chain returned no response and no recorded exception"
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

    result_text = _extract_text(response.content).strip()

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
    chain_builder: ChainBuilder | None = None,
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

    messages = _build_messages(content, instruction)

    def _factory(entry: ChainEntry) -> Runnable:
        return entry.model.with_structured_output(schema, include_raw=True)

    response, model_label, is_fallback, last_exc, attempt_label = await _invoke_chain(
        chain, messages, runnable_factory=_factory
    )

    if response is None:
        if last_exc is None:
            raise RuntimeError(
                "llm.call: chain returned no response and no recorded exception"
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

    if not isinstance(response, dict) or "parsed" not in response:
        raise RuntimeError(
            f"llm.call_structured: with_structured_output(include_raw=True) "
            f"returned an unexpected shape (missing 'parsed' key). "
            f"got_type={type(response).__name__} "
            f"keys={sorted(response.keys()) if isinstance(response, dict) else 'n/a'}"
        )
    parsed: T | None = response["parsed"]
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
        raw_text = _extract_text(raw_message.content)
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
