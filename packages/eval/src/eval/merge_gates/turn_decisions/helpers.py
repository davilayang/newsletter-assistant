"""LLM-direct test harness for turn_decisions evals.

Calls the LLM directly (no LiveKit session) with tool definitions extracted
from @function_tool decorated functions. Tests tool SELECTION, not tool
EXECUTION — we verify the model picks the right tool with the right arguments.
"""


import os

from dataclasses import dataclass, field

from core.config_loaders import load_models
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


def resolve_probe_model_key() -> str:
    """Which `config/models.yaml` LLM backend the probes run against.

    Read from `PROBE_MODEL_KEY`, defaulting to `primary`. An undeclared key is a
    hard error: silently falling back to primary would mean a run labelled as
    testing one backend actually tested another.
    """
    key = os.getenv("PROBE_MODEL_KEY", "primary")
    # Restricted to the voice-loop LLM chain. `stt`, `tts` and `sub_agent_*`
    # blocks in models.yaml also carry a `model:` key, but building a chat LLM
    # from a speech backend fails deep in the provider with a confusing error
    # rather than here with a config one. Mirrors `agent.model_factory
    # ._CHAIN_KEYS`, which eval cannot import — the agent package already
    # depends on newsletter-eval, so that edge would be a cycle.
    declared = {
        name
        for name in ("primary", "secondary", "fallback")
        if isinstance(load_models().get(name), dict)
    }
    if key not in declared:
        raise ValueError(
            f"PROBE_MODEL_KEY={key!r} is not an LLM backend declared in "
            f"config/models.yaml as a voice-loop LLM; declared: {sorted(declared)}"
        )
    return key


async def run_turn_decisions(
    system_prompt: str,
    tools: list,
    turns: list[dict],
    chain_key: str = "primary",
) -> LlmProbeResponse:
    """Call LLM directly with tool definitions and return the response.

    Args:
        system_prompt: The agent system prompt.
        tools: List of @function_tool decorated functions.
        turns: Conversation turns, each a dict with "role" and "content".
        chain_key: Which `config/models.yaml` LLM backend to run against.

    Returns:
        LlmProbeResponse with text and tool_calls from the LLM.
    """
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
    # Drive production's own LLM object rather than assembling a request here.
    # The model, API surface, transport, reasoning effort and kwargs all come
    # from `config/models.yaml` via the agent factory — so when a backend moves
    # surface, the probes follow with no edit, and a plugin-level break (a bad
    # kwarg, a dead transport) fails the suite instead of hiding from it.
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(turns)

    turn = await run_turn(messages, tools=tools, chain_key=chain_key)

    result = LlmProbeResponse(text=turn.text)
    for tc in turn.tool_calls:
        result.tool_calls.append(ToolCall(name=tc.name, arguments=tc.arguments))
    return result
