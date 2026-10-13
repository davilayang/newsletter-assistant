"""Drive one probe turn through the LLM object production builds.

The harness used to call the OpenAI SDK directly and assemble its own request.
That gap is why two crash-on-every-session bugs shipped invisibly — a
websocket transport that failed every call, and a wrong kwarg name
(`max_completion_tokens` where the Responses class wants `max_output_tokens`)
that killed the job process on connect. Neither is reachable by a suite that
never instantiates the plugin.

Here the LLM comes from `agent.model_factory`, reading `config/models.yaml`
like production does, so the API surface, transport, effort setting and kwargs
are production's. When a backend moves surface, the harness follows with no
edit — which is the whole point of an eval.

One deliberate difference: the test layer asks for a reasoning summary, which
production never requests, so `run_turn` can print why the model chose what
it did.
"""

import time

from dataclasses import dataclass, field
from typing import Any

from opentelemetry import trace as otel_trace

from eval._shared.prod_chat_ctx import build_chat_ctx


@dataclass
class ProdToolCall:
    name: str
    arguments: str
    call_id: str = ""


@dataclass
class ProdTurnResult:
    """One assistant turn: what it said, what it called, how long it took."""

    text: str | None
    tool_calls: list[ProdToolCall] = field(default_factory=list)
    ttft_ms: float = 0.0
    total_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    # The backend that answered, read off the LLM object rather than assumed —
    # which backend runs is decided by config/models.yaml, not by the caller.
    model_label: str = ""


# Every probe shares the same system prompt + tool schemas prefix, so a healthy
# run bills most input at the cached rate. Aggregated here so a prefix change
# that silently kills caching shows up as a number rather than a bill.
_CACHE_STATS: dict[str, int] = {"input": 0, "cached": 0}


def cache_stats() -> dict[str, int]:
    return dict(_CACHE_STATS)


def reset_cache_stats() -> None:
    """Zero the counters so a reported ratio covers one suite run, not
    everything since the process started."""
    _CACHE_STATS["input"] = 0
    _CACHE_STATS["cached"] = 0


# eval must not import the agent package: `newsletter-agent` already depends on
# `newsletter-eval`, so an eval -> agent import is a dependency cycle that only
# survives because the dev workspace installs everything editable. The test
# layer, which may import both, registers the factory instead.
_llm_provider: Any = None


def register_llm_provider(fn: Any) -> None:
    """Register the callable that builds a production LLM for a models.yaml key."""
    global _llm_provider
    _llm_provider = fn


def build_llm(key: str = "primary"):
    """The production backend for `key` in `config/models.yaml`."""
    if _llm_provider is None:
        raise RuntimeError(
            "no LLM provider registered — call register_llm_provider() from the "
            "test layer (see tests/agent/conftest.py) so evals drive the same "
            "LLM production builds"
        )
    return _llm_provider(key)


async def _print_reasoning(llm: Any, response_id: str) -> None:
    """Print and trace the reasoning behind one turn, read back from the
    stored response. The `reasoning` span nests under the probe's trace.

    The LiveKit Responses plugin drops reasoning items from the stream, so the
    stored copy (`store=True`) is the only place the summary can be read.
    """
    try:
        response = await llm._client.responses.retrieve(response_id)
        summary = " ".join(
            s.text
            for item in response.output
            if item.type == "reasoning"
            for s in item.summary
        )
        usage = response.usage
        tokens = usage.output_tokens_details.reasoning_tokens if usage else 0
        print(f"reasoning ({tokens} tokens): {summary or '(no summary)'}")
        with otel_trace.get_tracer("newsletter-eval").start_as_current_span(
            "reasoning"
        ) as span:
            span.set_attribute("langfuse.observation.output", summary)
            span.set_attribute("langfuse.observation.metadata.reasoning_tokens", tokens)
    except Exception as exc:
        # Diagnostic only: a lost reasoning line must never fail the probe.
        print(f"reasoning unavailable: {type(exc).__name__}")


async def run_turn(
    messages: list[dict[str, Any]],
    *,
    tools: list,
    llm: Any | None = None,
    chain_key: str = "primary",
) -> ProdTurnResult:
    """Stream one turn and collect the assistant's text and tool calls.

    `llm` is injectable for tests; left unset, the production factory builds it.
    """
    if llm is None:
        llm = build_llm(chain_key)

    ctx = build_chat_ctx(messages)
    parts: list[str] = []
    calls: list[ProdToolCall] = []

    t0 = time.monotonic()
    ttft: float | None = None
    prompt_tokens = completion_tokens = cached_tokens = 0
    response_id = ""
    stream = llm.chat(chat_ctx=ctx, tools=tools)
    try:
        async for chunk in stream:
            if ttft is None:
                ttft = (time.monotonic() - t0) * 1000.0
            response_id = chunk.id
            if usage := getattr(chunk, "usage", None):
                prompt_tokens = usage.prompt_tokens
                completion_tokens = usage.completion_tokens
                cached_tokens = usage.prompt_cached_tokens
            delta = getattr(chunk, "delta", None)
            if delta is None:
                continue
            if delta.content:
                parts.append(delta.content)
            for tc in delta.tool_calls or []:
                calls.append(
                    ProdToolCall(
                        name=tc.name, arguments=tc.arguments, call_id=tc.call_id
                    )
                )
    finally:
        await stream.aclose()
    total_ms = (time.monotonic() - t0) * 1000.0

    if response_id.startswith("resp_"):
        await _print_reasoning(llm, response_id)

    _CACHE_STATS["input"] += prompt_tokens
    _CACHE_STATS["cached"] += cached_tokens

    text = "".join(parts)
    if not text and not calls:
        # A lost reply and a silent agent are both "" by the time we get here.
        # Scoring it either way is wrong: a ban-list assertion is *satisfied* by
        # "", so a dropped reply would report green. Empty text alone stays
        # legal — a turn answered by a tool call has no spoken part.
        raise RuntimeError(
            "LLM turn returned no text and no tool call — the reply was lost "
            "in transit or the completion came back empty. Re-run; if it "
            "persists, the backend in config/models.yaml is failing silently."
        )

    return ProdTurnResult(
        text=text or None,
        tool_calls=calls,
        ttft_ms=ttft or 0.0,
        total_ms=total_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cached_tokens=cached_tokens,
        model_label=getattr(llm, "_label", "") or getattr(llm, "model", ""),
    )
