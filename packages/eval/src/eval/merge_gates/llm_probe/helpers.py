"""LLM-direct test harness for llm_probe evals.

Calls the LLM directly (no LiveKit session) with tool definitions extracted
from @function_tool decorated functions. Tests tool SELECTION, not tool
EXECUTION — we verify the model picks the right tool with the right arguments.
"""

import os

from dataclasses import dataclass, field

from core.llm.params import model_quirk_kwargs
from livekit.agents.llm import ToolContext

from eval._shared.common import to_responses_input, to_responses_tools
from eval._shared.eval_client import build_eval_client


@dataclass
class ToolCall:
    """A single tool call from the LLM response."""

    name: str
    arguments: str  # raw JSON string


@dataclass
class LlmProbeResponse:
    """Collected response from an LLM-probe run."""

    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


def extract_tool_schemas(tools: list) -> list[dict]:
    """Extract OpenAI-compatible tool JSON schemas from @function_tool functions.

    Uses LiveKit's ToolContext.parse_function_tools() which handles
    FunctionTool → Pydantic model → JSON schema conversion.
    """
    tool_ctx = ToolContext(tools)
    # Use strict=False (legacy) for broader model compatibility in tests
    return tool_ctx.parse_function_tools("openai", strict=False)


# Aggregate prompt-cache accounting across a suite run; read by the pytest
# shim's teardown so a run reports how much of its input was billed at the
# cached rate.
_CACHE_STATS: dict[str, int] = {"input": 0, "cached": 0}


def cache_stats() -> dict[str, int]:
    return dict(_CACHE_STATS)


async def run_llm_probe(
    system_prompt: str,
    tools: list,
    turns: list[dict],
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    temperature: float | None = None,
) -> LlmProbeResponse:
    """Call LLM directly with tool definitions and return the response.

    Args:
        system_prompt: The agent system prompt.
        tools: List of @function_tool decorated functions.
        turns: Conversation turns, each a dict with "role" and "content".
        model: Model name. Defaults to EVAL_MODEL env var or "gpt-4.1-mini".
        base_url: API base URL. Defaults to EVAL_BASE_URL env var.
        api_key: API key. Defaults to EVAL_API_KEY or OPENAI_API_KEY env var.
        temperature: Sampling temperature. Default 0 for deterministic output. None to omit (for models that reject it).

    Returns:
        LlmProbeResponse with text and tool_calls from the LLM.
    """
    model = model or os.getenv("EVAL_MODEL")
    if not model:
        raise ValueError(
            "EVAL_MODEL not set. Configure it in .env.eval " "(see .env.eval.example)."
        )
    base_url = base_url or os.getenv("EVAL_BASE_URL") or None
    api_key = api_key or os.getenv("EVAL_API_KEY")
    if not api_key:
        raise ValueError(
            "EVAL_API_KEY not set. Configure it in .env.eval "
            "(see .env.eval.example)."
        )

    # Uses OpenAI SDK — works with any OpenAI-compatible endpoint
    # (OpenAI, Ollama, vLLM, Together, etc.). For non-OpenAI providers
    # (Anthropic, Gemini), use a proxy like LiteLLM or swap the client.
    client = build_eval_client(api_key=api_key, base_url=base_url)

    tool_schemas = extract_tool_schemas(tools)

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(turns)

    # EVAL_REASONING_EFFORT mirrors the `reasoning_effort` key a backend
    # declares in config/models.yaml. When set, probes run through the
    # Responses API exactly as production does — otherwise they would measure
    # the Chat Completions path the voice loop no longer takes. The API
    # rejects `temperature` at any effort above "none", so the determinism pin
    # is dropped on that path.
    effort = os.getenv("EVAL_REASONING_EFFORT")
    if effort:
        # Every probe shares the same ~3.6k-token prefix (system prompt + tool
        # schemas) ahead of its fixture turns, so prompt caching applies at a
        # 90% input discount. Cache lookups are per-machine; a stable
        # `prompt_cache_key` groups the suite's requests so they route to where
        # the cached prefix lives. `_CACHE_STATS` records what actually hit, so
        # a prefix change that silently kills caching is visible rather than
        # just expensive.
        response = await client.responses.create(
            model=model,
            instructions=system_prompt,
            input=to_responses_input(messages),
            tools=to_responses_tools(tool_schemas),
            reasoning={"effort": effort},
            prompt_cache_key="llm_probe",
        )
        if usage := getattr(response, "usage", None):
            _CACHE_STATS["input"] += getattr(usage, "input_tokens", 0)
            details = getattr(usage, "input_tokens_details", None)
            _CACHE_STATS["cached"] += (
                getattr(details, "cached_tokens", 0) if details else 0
            )
        result = LlmProbeResponse(text=response.output_text or None)
        for item in response.output:
            if item.type == "function_call":
                result.tool_calls.append(
                    ToolCall(name=item.name, arguments=item.arguments)
                )
        return result

    kwargs: dict = dict(
        model=model,
        messages=messages,
        tools=tool_schemas if tool_schemas else None,
        **model_quirk_kwargs(model),
    )
    if temperature is not None:
        kwargs["temperature"] = temperature

    response = await client.chat.completions.create(**kwargs)

    choice = response.choices[0]
    message = choice.message

    result = LlmProbeResponse(text=message.content)

    if message.tool_calls:
        for tc in message.tool_calls:
            result.tool_calls.append(
                ToolCall(name=tc.function.name, arguments=tc.function.arguments)
            )

    return result
