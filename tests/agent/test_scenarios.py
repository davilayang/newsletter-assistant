# tests/agent/test_scenarios.py
"""DeepEval scenario tests for the newsletter voice agent.

Scenarios are defined in tests/agent/scenarios/*.yaml — add a YAML entry to
add a test, no Python code needed. Use `variations` for alternative phrasings.

Tests call the LLM directly (no LiveKit session) and assert tool selection
with DeepEval metrics (ToolCorrectnessMetric, ArgumentCorrectnessMetric).

Run:
    uv run poe test-eval                          # all scenarios
    uv run poe test-eval-one newsletter_name      # by name (substring match)
    uv run poe test-eval-one stt                  # all STT scenarios

Requires: OPENAI_API_KEY (or EVAL_MODEL + EVAL_API_KEY + EVAL_BASE_URL)
"""

import json
import os

from pathlib import Path

import pytest
import yaml

from deepeval import assert_test
from deepeval.metrics import ArgumentCorrectnessMetric, ToolCorrectnessMetric
from deepeval.test_case import LLMTestCase
from deepeval.test_case import ToolCall as DeepEvalToolCall
from openai import AsyncOpenAI

from .test_helpers import run_scenario

# Skip module entirely if eval config is missing — avoids collecting 69 skipped tests
if not os.getenv("EVAL_MODEL") or not os.getenv("EVAL_API_KEY"):
    pytest.skip(
        "EVAL_MODEL or EVAL_API_KEY not set (configure in .env.eval)",
        allow_module_level=True,
    )

pytestmark = [
    pytest.mark.eval,
]

# Tool names — passed to ToolCorrectnessMetric so it can
# assess selection optimality across the full tool set.
# Descriptions are populated lazily in test_scenario() via _build_tool_descriptions().
_TOOL_NAMES = [
    "fetch_subscription",
    "fetch_subscription",
    "fetch_subscription_item",
    "fetch_user_content",
    "ask_about_content",
    "save_note",
    "index_content",
    "recall",
]

# --- Load scenarios from YAML ---

_SCENARIOS_DIR = Path(__file__).resolve().parent / "scenarios"


def _load_and_expand_scenarios() -> list[dict]:
    """Load scenarios from all YAML files in scenarios/ and expand variations.

    A scenario with `variations` produces N+1 test cases: the original `turns`
    plus one per variation (replacing the last user turn's content).
    """
    raw = []
    for yaml_file in sorted(_SCENARIOS_DIR.glob("*.yaml")):
        raw.extend(yaml.safe_load(yaml_file.read_text()) or [])

    expanded = []

    for scenario in raw:
        # Always include the base scenario
        expanded.append(scenario)

        variations = scenario.get("variations", [])
        if not variations:
            continue

        for variation in variations:
            # Deep-copy turns and replace the last user message
            import copy

            variant = copy.deepcopy(scenario)
            variant.pop("variations", None)

            # Find and replace the last user turn
            for turn in reversed(variant["turns"]):
                if turn["role"] == "user":
                    turn["content"] = variation
                    break

            # Create a short slug from the variation for the test ID
            slug = variation[:40].replace(" ", "_").replace("/", "_")
            variant["name"] = f"{scenario['name']}::{slug}"
            expanded.append(variant)

    return expanded


def _scenario_ids(scenarios: list[dict]) -> list[str]:
    return [s["name"] for s in scenarios]


_ALL_SCENARIOS = _load_and_expand_scenarios()


# --- Helpers ---


def _tool_calls_to_deepeval(
    tool_calls, tool_descriptions: dict[str, str] | None = None
) -> list[DeepEvalToolCall]:
    """Convert our ToolCall objects to DeepEval ToolCall format.

    Args:
        tool_calls: List of ToolCall from run_scenario response.
        tool_descriptions: Map of tool name → description from tool schemas.
            Populating `description` improves LLM-as-judge metrics
            (ArgumentCorrectnessMetric) by giving the judge context.
    """
    descriptions = tool_descriptions or {}
    result = []
    for tc in tool_calls:
        try:
            args = json.loads(tc.arguments) if tc.arguments else {}
        except json.JSONDecodeError:
            args = {}
        result.append(
            DeepEvalToolCall(
                name=tc.name,
                description=descriptions.get(tc.name, ""),
                input_parameters=args,
            )
        )
    return result


def _build_tool_descriptions(tools: list) -> dict[str, str]:
    """Extract tool name → description map from @function_tool functions."""
    from .test_helpers import extract_tool_schemas

    schemas = extract_tool_schemas(tools)
    return {
        s["function"]["name"]: s["function"].get("description", "") for s in schemas
    }


# --- Response-text assertion helpers ---
#
# Opt-in via YAML keys. Skip silently if the scenario does not define them.
#
#   response_must_not_contain: ["the article", "discusses"]   # case-insensitive
#   response_must_contain_any: ["Andrej", "Leonie"]           # at least one
#   response_llm_judge:
#     - question: "Does the response name a specific person?"
#       expected: "yes"
#
# Substring checks are deterministic. The LLM-judge check uses EVAL_MODEL
# as a yes/no rubric — same client as run_scenario, so no new credentials.


def _assert_must_not_contain(text: str, forbidden: list[str]) -> None:
    lower = (text or "").lower()
    hits = [phrase for phrase in forbidden if phrase.lower() in lower]
    assert (
        not hits
    ), f"Response contained forbidden phrase(s) {hits!r}. Full response: {text!r}"


def _assert_must_contain_any(text: str, required: list[str]) -> None:
    lower = (text or "").lower()
    hits = [phrase for phrase in required if phrase.lower() in lower]
    assert (
        hits
    ), f"Response did not contain any of {required!r}. Full response: {text!r}"


async def _judge_yes_no(question: str, response_text: str) -> str:
    """Ask EVAL_MODEL a yes/no question about response_text. Returns "yes" or "no"."""
    # Module-level skip-guard guarantees EVAL_MODEL + (EVAL_API_KEY or OPENAI_API_KEY).
    model = os.environ["EVAL_MODEL"]
    api_key = os.getenv("EVAL_API_KEY") or os.getenv("OPENAI_API_KEY")
    base_url = os.getenv("EVAL_BASE_URL") or None
    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    judge_system = (
        "You are an evaluator. Given a model response and a yes/no question "
        "about it, answer with exactly one word: 'yes' or 'no'. No punctuation, "
        "no explanation."
    )
    judge_user = (
        f"Model response:\n---\n{response_text}\n---\n\nQuestion: {question}\n\n"
        f"Answer (yes or no):"
    )
    resp = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": judge_system},
            {"role": "user", "content": judge_user},
        ],
        temperature=0,
    )
    answer = (resp.choices[0].message.content or "").strip().lower()
    # Normalise — first word only
    answer = answer.split()[0].rstrip(".,!?") if answer else ""
    return answer if answer in ("yes", "no") else "no"


async def _run_response_assertions(scenario: dict, response_text: str | None) -> None:
    forbidden = scenario.get("response_must_not_contain") or []
    required_any = scenario.get("response_must_contain_any") or []
    judge_specs = scenario.get("response_llm_judge") or []

    if not (forbidden or required_any or judge_specs):
        return

    text = response_text or ""

    if forbidden:
        _assert_must_not_contain(text, forbidden)
    if required_any:
        _assert_must_contain_any(text, required_any)

    for spec in judge_specs:
        question = spec["question"]
        expected = spec.get("expected", "yes").lower()
        answer = await _judge_yes_no(question, text)
        assert answer == expected, (
            f"LLM judge mismatch for question {question!r}: "
            f"expected {expected!r}, got {answer!r}. "
            f"Response: {text!r}"
        )


def _build_openai_turns(yaml_turns: list[dict]) -> list[dict]:
    """Convert YAML turn format to OpenAI chat message format.

    Handles multi-turn scenarios with assistant tool_calls and tool results.
    """
    messages = []
    # Track tool_call_ids for matching tool responses
    _call_counter = 0

    for turn in yaml_turns:
        role = turn["role"]

        if role == "user":
            messages.append({"role": "user", "content": turn["content"]})

        elif role == "assistant":
            msg: dict = {"role": "assistant", "content": turn.get("content")}
            if "tool_calls" in turn and turn["tool_calls"]:
                msg["tool_calls"] = []
                for tc in turn["tool_calls"]:
                    _call_counter += 1
                    msg["tool_calls"].append(
                        {
                            "id": f"call_{_call_counter}",
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": tc.get("arguments", "{}"),
                            },
                        }
                    )
            messages.append(msg)

        elif role == "tool":
            # Find the matching tool_call_id from the previous assistant message
            tool_name = turn.get("tool_call_name", "")
            call_id = None
            # Walk backward to find the assistant message with this tool call
            for prev in reversed(messages):
                if prev["role"] == "assistant" and "tool_calls" in prev:
                    for tc in prev["tool_calls"]:
                        if tc["function"]["name"] == tool_name:
                            call_id = tc["id"]
                            break
                    if call_id:
                        break
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id or f"call_{_call_counter}",
                    "content": turn["content"],
                }
            )

    return messages


# --- Parametrized test ---


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", _ALL_SCENARIOS, ids=_scenario_ids(_ALL_SCENARIOS))
async def test_scenario(scenario: dict, system_prompt: str, all_tools: list):
    """Data-driven scenario test loaded from config/eval_scenarios.yaml."""
    turns = _build_openai_turns(scenario["turns"])

    # Build input for DeepEval: for multi-turn scenarios, summarize the
    # conversation so the judge can evaluate tool selection in context.
    user_messages = [t["content"] for t in scenario["turns"] if t["role"] == "user"]
    if len(user_messages) > 1:
        context_msgs = " → ".join(user_messages[:-1])
        user_input = (
            f"[Conversation context: user previously said: {context_msgs}] "
            f"Latest user message: {user_messages[-1]}"
        )
    else:
        user_input = user_messages[0]

    response = await run_scenario(
        system_prompt=system_prompt,
        tools=all_tools,
        turns=turns,
    )

    tool_descriptions = _build_tool_descriptions(all_tools)
    tools_called = _tool_calls_to_deepeval(response.tool_calls, tool_descriptions)
    expected_tool_names = scenario.get("expected_tools", [])
    expected_tools = [DeepEvalToolCall(name=name) for name in expected_tool_names]

    # When no tools are expected, assert directly — ToolCorrectnessMetric
    # doesn't handle the "expect nothing, got nothing" case correctly
    # with should_exact_match=True.
    if not expected_tool_names:
        assert not response.tool_calls, (
            f"Expected no tool calls but got: "
            f"{[(tc.name, tc.arguments) for tc in response.tool_calls]}"
        )
        await _run_response_assertions(scenario, response.text)
        return

    test_case = LLMTestCase(
        input=user_input,
        actual_output=response.text or "",
        expected_tools=expected_tools,
        tools_called=tools_called,
    )

    available_tools = [
        DeepEvalToolCall(name=name, description=tool_descriptions.get(name, ""))
        for name in _TOOL_NAMES
    ]

    metrics = [
        ToolCorrectnessMetric(
            available_tools=available_tools,
            should_exact_match=scenario.get("exact_match", False),
        ),
    ]

    if not scenario.get("skip_argument_check", False):
        metrics.append(ArgumentCorrectnessMetric())

    assert_test(test_case, metrics)
    await _run_response_assertions(scenario, response.text)
