# src/core/llm.py
# Single-turn LLM calls outside the main voice ChatContext.
#
# Owns: call() — system + user → response, with primary→fallback chain
# iteration and telemetry. Used by content extraction, classifiers, and
# background regeneration jobs across agent/, knowledge/, and mcp/.
#
# Stays free of any direct agent/ or knowledge/ dependency. Three
# injection points let `agent.tracing.init()` wire the Langfuse
# observation sink, session-id provider, and llm-event sink at boot.
# Chain construction lives here directly (no register_chain_builder
# indirection — that pattern was Phase-1-only scaffolding for the
# livekit-shaped chain factories that lived in agent.model_factory).

import asyncio
import logging
import time

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr

from core.config import settings
from core.registry import load_models

T = TypeVar("T", bound=BaseModel)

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


@dataclass
class ChainEntry:
    """One backend in a primary→fallback chain.

    Wraps a langchain `BaseChatModel` with the two attributes the call
    loop needs: a label (for telemetry — `<provider>/<model>`) and an
    attempt timeout (seconds). Avoids monkey-patching attributes onto
    the pydantic-based ChatOpenAI class.
    """

    model: BaseChatModel
    label: str
    attempt_timeout: float


_observation_sink: Callable[..., None] | None = None
_session_id_provider: Callable[[], str | None] | None = None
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


def register_llm_event_sink(fn: Callable[..., None] | None) -> None:
    """Register a function that persists an LLM-usage event (typically
    `knowledge.session_store.append_llm_event`). Decoupled via injection
    so `core` doesn't import `knowledge` — that would close a circular
    workspace dependency since `knowledge` already depends on `core`.
    When unset, events are silently dropped.
    """
    global _llm_event_sink
    _llm_event_sink = fn


# ---------------------------------------------------------------------------
# Chain factory — reads config/models.yaml directly via core.registry.
# Lives in core (not agent.model_factory) so callers from any package
# (knowledge.profile_processor, mcp_server.extraction_cache,
# agent.tools.*) share one source of truth.
# ---------------------------------------------------------------------------

_SUB_AGENT_CHAIN_KEYS = ("sub_agent_primary", "sub_agent_fallback")
_INTENT_CLASSIFIER_CHAIN_KEYS = (
    "intent_classifier_primary",
    "intent_classifier_fallback",
)


def _resolve_api_key(provider: str) -> str:
    """Pick the right env-backed API key for a provider.

    Returns "" when the provider is unknown OR when the env var is unset
    — in that case `_build_chat_model` passes `api_key=None` to
    `ChatOpenAI`, which falls through to reading `OPENAI_API_KEY` from
    the process environment. Loud-log at info level so the env-fallback
    is observable; without this, a misconfigured `.env` that wipes the
    key still appears to work locally because the shell has it exported.
    """
    key = {
        "openai": settings.openai_api_key,
        "ollama": settings.ollama_api_key,
        "groq": settings.groq_api_key,
    }.get(provider, "")
    if not key:
        logger.info(
            "llm: no api_key in settings for provider=%s; ChatOpenAI will "
            "fall through to env (OPENAI_API_KEY)",
            provider,
        )
    return key


def _build_chat_model(
    cfg: dict[str, Any],
    *,
    temperature: float,
    max_tokens: int,
) -> ChainEntry:
    """Build one ChainEntry from a YAML config dict.

    Today every provider in `models.yaml` (OpenAI, Ollama Cloud) speaks
    the OpenAI-compatible API, so `ChatOpenAI(base_url=…)` covers both.
    If a Groq backend appears, add `langchain-groq` and branch here.
    """
    provider = cfg["provider"]
    model = cfg["model"]
    base_url = cfg.get("base_url") or None  # empty string → None
    api_key = _resolve_api_key(provider)

    chat = ChatOpenAI(
        model=model,
        api_key=SecretStr(api_key) if api_key else None,
        base_url=base_url,
        temperature=temperature,
        max_completion_tokens=max_tokens,
    )
    return ChainEntry(
        model=chat,
        label=f"{provider}/{model}",
        attempt_timeout=float(cfg.get("attempt_timeout", 60.0)),
    )


def _build_chain(
    keys: Sequence[str],
    *,
    temperature: float,
    max_tokens: int,
) -> list[ChainEntry]:
    cfg = load_models()
    chain_cfgs = [cfg[k] for k in keys if k in cfg]
    if not chain_cfgs:
        raise RuntimeError(
            f"No LLM configured for {tuple(keys)} in config/models.yaml."
        )
    return [
        _build_chat_model(c, temperature=temperature, max_tokens=max_tokens)
        for c in chain_cfgs
    ]


def build_sub_agent_chain(
    temperature: float = 0.3,
    max_completion_tokens: int = 1500,
) -> list[ChainEntry]:
    """Default chain for content extraction, ask_about_content, and
    background regen — long timeouts sized for article-length inputs."""
    return _build_chain(
        _SUB_AGENT_CHAIN_KEYS,
        temperature=temperature,
        max_tokens=max_completion_tokens,
    )


def build_intent_classifier_chain(
    temperature: float = 0.0,
    max_completion_tokens: int = 10,
) -> list[ChainEntry]:
    """Per-turn classifier chain. Primary timeout is tight (~3s) so
    Ollama Cloud tail latency doesn't bleed into user-felt response
    time. Falls back to the sub-agent chain when no classifier-specific
    config is present — keeps older `config/models.yaml` files working.
    """
    cfg = load_models()
    if not any(k in cfg for k in _INTENT_CLASSIFIER_CHAIN_KEYS):
        logger.warning(
            "intent_classifier_primary/fallback missing from models.yaml; "
            "falling back to sub-agent chain (20s/60s timeouts). Add the "
            "`intent_classifier_*` block to restore the 3s budget."
        )
        return build_sub_agent_chain(
            temperature=temperature, max_completion_tokens=max_completion_tokens
        )
    return _build_chain(
        _INTENT_CLASSIFIER_CHAIN_KEYS,
        temperature=temperature,
        max_tokens=max_completion_tokens,
    )


# ---------------------------------------------------------------------------
# Internal helpers shared by call() and call_structured().
# ---------------------------------------------------------------------------


async def _invoke_chain(
    chain: list[ChainEntry],
    messages: list,
    *,
    runnable_factory: Callable[[ChainEntry], Runnable],
) -> tuple[Any, str, bool, Exception | None, str]:
    """Iterate primary→fallback chain until one succeeds.

    `runnable_factory` builds the per-entry runnable. For plain `call`
    it's `lambda e: e.model`. For `call_structured` it wraps in
    `.with_structured_output(schema, include_raw=True)` so the response
    is a dict with `parsed` and `raw` keys.

    Returns: (response, model_label, is_fallback, last_exc, attempt_label).
    response is None when every backend failed.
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
            logger.warning(
                "llm.call: %s failed: %s",
                attempt_label,
                exc,
                exc_info=True,
            )

    return response, model_label, is_fallback, last_exc, attempt_label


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
    extra_observation_metadata: dict | None = None,
) -> tuple[int | None, int | None]:
    """Side-effect block shared by call() and call_structured():
    extract usage, write llm_event row, emit observation. Returns the
    (input_tokens, output_tokens) pair so the caller can put them on
    the returned LLMCallResult."""
    usage = getattr(raw_message, "usage_metadata", None) or {}
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")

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

    if _observation_sink is not None:
        _observation_sink(
            name=f"llm:{caller_name}",
            instruction=instruction,
            content=content,
            output=output_text,
            model=model_label,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            duration_ms=duration_ms,
            trace_id=trace_id,
            metadata=extra_observation_metadata,
        )

    return input_tokens, output_tokens


# ---------------------------------------------------------------------------
# call() — the main entry point.
# ---------------------------------------------------------------------------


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

    Builds a [SystemMessage, HumanMessage] pair and iterates the
    configured backend chain (primary → fallback) until one succeeds.
    The result never enters the main agent's context — this is for
    ad-hoc tasks (extraction, classification, background regen,
    summarisation).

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
        chain_builder: Override the default chain factory (used by
            `intent_classifier` to swap in its tighter chain). Defaults
            to `build_sub_agent_chain`.
        trace_id: Pin the observation to a specific turn trace.
            Background regen callers (e.g. profile_processor in a daemon
            thread) should snapshot the triggering turn's trace_id at
            schedule time and pass it here. Omit for live in-loop
            callers.

    Returns:
        LLMCallResult with the response text and metrics.

    Raises:
        RuntimeError: if every backend in the chain fails.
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
        chain,
        messages,
        runnable_factory=lambda entry: entry.model,
    )

    if response is None:
        assert last_exc is not None  # chain builder guarantees non-empty
        _raise_all_backends_failed(
            last_exc=last_exc,
            attempt_label=attempt_label,
            caller_name=caller_name,
            session_id=session_id,
            content_len=len(content),
            instruction_len=len(instruction),
            max_completion_tokens=max_completion_tokens,
        )

    # langchain AIMessage.content is str for chat-style models (a list
    # of content blocks for multimodal — not a concern for these callers
    # which always send plain text instructions).
    text_content = (
        response.content if isinstance(response.content, str) else str(response.content)
    )
    result = text_content.strip()

    duration_ms = (time.perf_counter() - start) * 1000

    input_tokens, output_tokens = _emit_telemetry(
        caller_name=caller_name,
        instruction=instruction,
        content=content,
        output_text=result,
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


# ---------------------------------------------------------------------------
# call_structured() — pydantic-typed result via langchain structured output.
# ---------------------------------------------------------------------------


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
    model's response into the supplied pydantic schema. Eliminates the
    "model returned JSON wrapped in ```json …``` fences" class of bugs
    that ad-hoc `json.loads(result.text)` callers used to hit.

    Args:
        schema: A `pydantic.BaseModel` subclass. The provider's native
            structured-output mechanism is used when available (OpenAI:
            tool-calling); other backends may fall back to JSON mode +
            internal parsing — langchain handles the dispatch.
        temperature: Default 0.1 (lower than `call`'s 0.3) since
            structured output benefits from determinism.

    Returns:
        ``(parsed_model, LLMCallResult)``. The result's `text` field
        carries the raw JSON the underlying AIMessage returned, useful
        for debugging when the parsed value looks wrong.

    Raises:
        RuntimeError: if every backend fails, or if the parsed value is
            missing (provider returned no structured payload).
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

    # include_raw=True asks langchain to return {"raw": AIMessage,
    # "parsed": ModelInstance | None, "parsing_error": Exception | None}
    # — gives us both the parsed result AND the AIMessage we need for
    # token-usage telemetry.
    def _factory(entry: ChainEntry) -> Runnable:
        return entry.model.with_structured_output(schema, include_raw=True)

    response, model_label, is_fallback, last_exc, attempt_label = await _invoke_chain(
        chain, messages, runnable_factory=_factory
    )

    if response is None:
        assert last_exc is not None
        _raise_all_backends_failed(
            last_exc=last_exc,
            attempt_label=attempt_label,
            caller_name=caller_name,
            session_id=session_id,
            content_len=len(content),
            instruction_len=len(instruction),
            max_completion_tokens=max_completion_tokens,
        )

    # langchain's structured-output wrapper returns a dict. The parsed
    # value can be None when the model refused structured output entirely
    # (provider doesn't support it / safety-blocked / bug). Surface that
    # as a RuntimeError rather than handing back `None` and forcing every
    # caller to None-check.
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
