"""LLM-direct test harness for llm_probe evals.

Calls the LLM directly (no LiveKit session) with tool definitions extracted
from @function_tool decorated functions. Tests tool SELECTION, not tool
EXECUTION — we verify the model picks the right tool with the right arguments.
"""


from dataclasses import dataclass, field

from livekit.agents.llm import ToolContext

from eval._shared.prod_llm import run_turn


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
    # Drive production's own LLM object rather than assembling a request here.
    # The model, API surface, transport, reasoning effort and kwargs all come
    # from `config/models.yaml` via the agent factory — so when a backend moves
    # surface, the probes follow with no edit, and a plugin-level break (a bad
    # kwarg, a dead transport) fails the suite instead of hiding from it.
    #
    # `model` / `base_url` / `api_key` / `temperature` are accepted for
    # backwards compatibility and ignored: they described a request this
    # function no longer builds.
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(turns)

    turn = await run_turn(messages, tools=tools)

    result = LlmProbeResponse(text=turn.text)
    for tc in turn.tool_calls:
        result.tool_calls.append(ToolCall(name=tc.name, arguments=tc.arguments))
    return result
