"""Scenario runner — drives one scenario through the LLM and asserts outcomes.

Used by the pytest shim at ``tests/agent/test_scenarios.py`` and any other
caller that wants to execute scenarios outside of pytest.

The runner performs three classes of assertion:

1. **Tool-call assertions** (DeepEval) — ``expected_tools`` / ``exact_match`` /
   ``skip_argument_check``.
2. **Substring response assertions** — ``response_must_not_contain`` /
   ``response_must_contain_any`` (case-insensitive).
3. **LLM-judge response assertions** — ``response_llm_judge`` (yes/no rubric
   evaluated via ``EVAL_MODEL``).

All three are opt-in per scenario via YAML keys.
"""

from __future__ import annotations

import json
import os

from typing import Any

from deepeval import assert_test  # type: ignore[attr-defined]
from deepeval.metrics import ArgumentCorrectnessMetric, ToolCorrectnessMetric
from deepeval.test_case import LLMTestCase
from deepeval.test_case import ToolCall as DeepEvalToolCall
from openai import AsyncOpenAI

from eval.scenario.helpers import ToolCall, extract_tool_schemas, run_scenario

# Tool names — passed to ToolCorrectnessMetric so it can
# assess selection optimality across the full tool set.
# Descriptions are populated lazily via _build_tool_descriptions().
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


# --- DeepEval bridging helpers ---


def _tool_calls_to_deepeval(
    tool_calls: list[ToolCall],
    tool_descriptions: dict[str, str] | None = None,
) -> list[DeepEvalToolCall]:
    """Convert our ToolCall objects to DeepEval ToolCall format.

    Populating ``description`` improves LLM-as-judge metrics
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
    # Module-level skip-guard in the pytest shim guarantees
    # EVAL_MODEL + (EVAL_API_KEY or OPENAI_API_KEY).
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


async def _run_response_assertions(
    scenario: dict[str, Any], response_text: str | None
) -> None:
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
    messages: list[dict] = []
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


# --- Top-level entry point ---


async def run_scenario_test(
    scenario: dict[str, Any],
    system_prompt: str,
    all_tools: list,
) -> None:
    """Execute one scenario end-to-end and raise AssertionError on failure.

    Drives the LLM with ``scenario['turns']`` then runs the configured
    tool-call and response-text assertions. Designed for use from a pytest
    parametrised test, but callable from any async context.
    """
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
    expected_tools = [
        DeepEvalToolCall(name=name, input_parameters={}) for name in expected_tool_names
    ]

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
        DeepEvalToolCall(
            name=name,
            description=tool_descriptions.get(name, ""),
            input_parameters={},
        )
        for name in _TOOL_NAMES
    ]

    metrics: list = [
        ToolCorrectnessMetric(
            available_tools=available_tools,
            should_exact_match=scenario.get("exact_match", False),
        ),
    ]

    if not scenario.get("skip_argument_check", False):
        metrics.append(ArgumentCorrectnessMetric())

    assert_test(test_case, metrics)
    await _run_response_assertions(scenario, response.text)
