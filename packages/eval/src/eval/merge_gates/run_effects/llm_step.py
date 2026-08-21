"""LLM client abstraction + OpenAI implementation for LLM-driven mode.

The runner accepts an `LLMClient` so unit tests can inject a stub
returning canned responses. The production `OpenAIClient` wraps the
same OpenAI Chat Completions surface `eval.merge_gates.turn_decisions.helpers` uses, but
adds wall-clock timing so the runner can persist `ttft_ms` /
`total_ms` to `sessions.db.llm_events`.
"""

import os

from dataclasses import dataclass
from typing import Any, Protocol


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
        tool_schemas: list[Any],
    ) -> LLMStepResponse:
        ...


class OpenAIClient:
    """Concrete `LLMClient` driving whatever backend `config/models.yaml` names.

    Despite the name it does not own an API surface: `step` delegates to
    `eval._shared.prod_llm.run_turn`, so the model, transport and kwargs are
    production's — and a turn that comes back with neither text nor a tool call
    raises there rather than being scored as an empty reply.

    Reads `EVAL_MODEL` / `EVAL_API_KEY` / `EVAL_BASE_URL` like
    `turn_decisions.helpers.run_turn_decisions`. Wall-clock timing is sampled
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
        self._llm: Any = None

    async def step(
        self,
        *,
        messages: list[dict[str, Any]],
        tool_schemas: list[Any],
    ) -> LLMStepResponse:
        # Drive production's own LLM object — same API surface, transport,
        # reasoning effort and kwargs, all from config/models.yaml. The harness
        # previously assembled its own request, which is why a wrong kwarg name
        # and a dead websocket transport both crashed every real session while
        # this suite stayed green.
        # KNOWN DIVERGENCE — probes omit production's session prefix.
        # At session start production injects 1-2 assistant messages ahead of the
        # conversation (`core.prompts.assembly.build_session_prefix`): the current
        # date and time, and prior-session summaries when any exist. Probes send the
        # system prompt straight into the fixture turns, so the model here does not
        # know the date and has no prior-session memory. Pre-dates the move to
        # production's LLM objects; harmless for most probes, wrong for anything
        # date-relative ("the latest from ...") or resume-shaped.
        #
        # To close it: prepend `build_session_prefix(summaries=[], timestamp_dt=...)`
        # to `messages` below. Freeze the timestamp rather than passing `now()`, or
        # probe outcomes stop reproducing across days; take summaries from an opt-in
        # fixture key so the resume path becomes testable. Note that
        # `assemble_full_context` is NOT usable here — it models history as strict
        # user/assistant alternation with no slot for tool calls, which probe
        # fixtures carry. Expect red counts and the prompt-cache ratio to shift when
        # this lands, since every probe gains two leading messages.
        import eval._shared.prod_llm as prod_llm

        # One LLM for the whole session, as production holds: the Responses
        # backend chains `previous_response_id` off the instance, so a fresh
        # object per hop would measure a first-turn request shape every time.
        if self._llm is None:
            self._llm = prod_llm.build_llm()
        turn = await prod_llm.run_turn(messages, tools=tool_schemas, llm=self._llm)
        return LLMStepResponse(
            text=turn.text,
            tool_calls=[
                LLMToolCall(id=tc.call_id, name=tc.name, arguments=tc.arguments)
                for tc in turn.tool_calls
            ],
            ttft_ms=turn.ttft_ms,
            total_ms=turn.total_ms,
            input_tokens=turn.prompt_tokens,
            output_tokens=turn.completion_tokens,
            model_label=turn.model_label or self.model,
            is_fallback=False,
        )
