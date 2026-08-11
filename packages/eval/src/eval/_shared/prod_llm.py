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
"""

import time

from dataclasses import dataclass, field
from typing import Any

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
    cached_tokens: int = 0


# Every probe shares the same system prompt + tool schemas prefix, so a healthy
# run bills most input at the cached rate. Aggregated here so a prefix change
# that silently kills caching shows up as a number rather than a bill.
_CACHE_STATS: dict[str, int] = {"input": 0, "cached": 0}


def cache_stats() -> dict[str, int]:
    return dict(_CACHE_STATS)


def build_llm(key: str = "primary"):
    """The production backend for `key` in `config/models.yaml`."""
    from agent.model_factory import build_llm_for

    return build_llm_for(key)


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
    prompt_tokens = cached_tokens = 0
    stream = llm.chat(chat_ctx=ctx, tools=tools)
    try:
        async for chunk in stream:
            if ttft is None:
                ttft = (time.monotonic() - t0) * 1000.0
            if usage := getattr(chunk, "usage", None):
                prompt_tokens = usage.prompt_tokens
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

    _CACHE_STATS["input"] += prompt_tokens
    _CACHE_STATS["cached"] += cached_tokens

    return ProdTurnResult(
        text="".join(parts) or None,
        tool_calls=calls,
        ttft_ms=ttft or 0.0,
        total_ms=(time.monotonic() - t0) * 1000.0,
        prompt_tokens=prompt_tokens,
        cached_tokens=cached_tokens,
    )
