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
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from core.config import settings
from core.registry import load_models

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
    """Pick the right env-backed API key for a provider."""
    return {
        "openai": settings.openai_api_key,
        "ollama": settings.ollama_api_key,
        "groq": settings.groq_api_key,
    }.get(provider, "")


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
    if not chain:
        raise RuntimeError(
            "llm.call: chain builder returned an empty chain — no backends "
            "to try. Check config/models.yaml has the relevant *_primary "
            "or *_fallback keys."
        )

    messages = [
        SystemMessage(content=instruction),
        HumanMessage(content=content),
    ]

    response = None
    model_label = "llm/unknown"
    is_fallback = False
    last_exc: Exception | None = None
    attempt_label = "llm/unknown"

    for idx, entry in enumerate(chain):
        attempt_label = f"llm/{entry.label}"
        try:
            response = await asyncio.wait_for(
                entry.model.ainvoke(messages), timeout=entry.attempt_timeout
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

    # langchain AIMessage.content is str for chat-style models (could be a
    # list of content blocks for multimodal — not a concern for these
    # callers which always send plain text instructions).
    text_content = (
        response.content if isinstance(response.content, str) else str(response.content)
    )
    result = text_content.strip()

    duration_ms = (time.perf_counter() - start) * 1000

    # langchain exposes token usage via `AIMessage.usage_metadata`, a
    # dict like {"input_tokens": N, "output_tokens": N, "total_tokens": N}.
    # Some backends don't populate it (older Ollama models, certain
    # proxies) — log None rather than fail.
    usage = getattr(response, "usage_metadata", None) or {}
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")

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
