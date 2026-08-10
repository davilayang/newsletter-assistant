"""LLM client abstraction + OpenAI implementation for LLM-driven mode.

The runner accepts an `LLMClient` so unit tests can inject a stub
returning canned responses. The production `OpenAIClient` wraps the
same OpenAI Chat Completions surface `eval.merge_gates.llm_probe.helpers` uses, but
adds wall-clock timing so the runner can persist `ttft_ms` /
`total_ms` to `sessions.db.llm_events`.
"""

import os
import time

from dataclasses import dataclass
from typing import Any, Protocol

from core.llm.params import model_quirk_kwargs

from eval._shared.common import to_responses_input, to_responses_tools


@dataclass
class LLMToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string


@dataclass
class LLMStepResponse:
    text: str | None
    tool_calls: list[LLMToolCall]
    ttft_ms: float
    total_ms: float
    input_tokens: int
    output_tokens: int
    model_label: str
    is_fallback: bool


class LLMClient(Protocol):
    async def step(
        self,
        *,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
    ) -> LLMStepResponse:
        ...


class OpenAIClient:
    """Concrete `LLMClient` over the OpenAI Chat Completions API.

    Reads `EVAL_MODEL` / `EVAL_API_KEY` / `EVAL_BASE_URL` like
    `llm_probe.helpers.run_llm_probe`. Wall-clock timing is sampled
    around the awaited call — coarse enough for p90 detection, not a
    substitute for in-process tracing.
    """

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float | None = 0.0,
    ):
        resolved_model = model or os.getenv("EVAL_MODEL")
        if not resolved_model:
            raise ValueError("EVAL_MODEL not set; configure .env.eval")
        resolved_api_key = api_key or os.getenv("EVAL_API_KEY")
        if not resolved_api_key:
            raise ValueError("EVAL_API_KEY not set; configure .env.eval")
        self.model: str = resolved_model
        self.api_key: str = resolved_api_key
        self.base_url = base_url or os.getenv("EVAL_BASE_URL") or None
        self.temperature = temperature

    async def step(
        self,
        *,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
    ) -> LLMStepResponse:
        from eval._shared.eval_client import build_eval_client

        client = build_eval_client(api_key=self.api_key, base_url=self.base_url)

        # EVAL_REASONING_EFFORT mirrors the `reasoning_effort` key a backend
        # declares in config/models.yaml — with it set, fixtures drive the
        # Responses API the way production does. The system prompt moves to
        # `instructions`, and `temperature` is dropped because the API rejects
        # it at any effort above "none".
        effort = os.getenv("EVAL_REASONING_EFFORT")
        if effort:
            system = next(
                (m["content"] for m in messages if m.get("role") == "system"), ""
            )
            t0 = time.monotonic()
            response = await client.responses.create(
                model=self.model,
                instructions=system,
                input=to_responses_input(messages),
                tools=to_responses_tools(tool_schemas) if tool_schemas else [],
                reasoning={"effort": effort},
            )
            t1 = time.monotonic()
            total_ms = (t1 - t0) * 1000.0
            reasoning_calls = [
                LLMToolCall(id=i.call_id, name=i.name, arguments=i.arguments)
                for i in response.output
                if i.type == "function_call"
            ]
            usage = response.usage
            return LLMStepResponse(
                text=response.output_text or None,
                tool_calls=reasoning_calls,
                ttft_ms=total_ms,  # coarse proxy until streaming is wired
                total_ms=total_ms,
                input_tokens=getattr(usage, "input_tokens", 0) if usage else 0,
                output_tokens=getattr(usage, "output_tokens", 0) if usage else 0,
                model_label=self.model,
                is_fallback=False,
            )

        kwargs: dict[str, Any] = dict(
            model=self.model,
            messages=messages,
            tools=tool_schemas if tool_schemas else None,
            **model_quirk_kwargs(self.model),
        )
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature

        t0 = time.monotonic()
        response = await client.chat.completions.create(**kwargs)
        t1 = time.monotonic()
        total_ms = (t1 - t0) * 1000.0

        choice = response.choices[0]
        message = choice.message

        tool_calls: list[LLMToolCall] = []
        if message.tool_calls:
            for tc in message.tool_calls:
                tool_calls.append(
                    LLMToolCall(
                        id=tc.id,
                        name=tc.function.name,
                        arguments=tc.function.arguments,
                    )
                )

        usage = getattr(response, "usage", None)
        input_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
        output_tokens = getattr(usage, "completion_tokens", 0) if usage else 0

        return LLMStepResponse(
            text=message.content,
            tool_calls=tool_calls,
            ttft_ms=total_ms,  # coarse proxy until streaming is wired
            total_ms=total_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model_label=self.model,
            is_fallback=False,
        )
