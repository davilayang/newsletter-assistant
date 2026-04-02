# tests/agent/test_scenarios.py
"""DeepEval scenario tests for the newsletter voice agent.

These tests verify the LLM selects the correct tools with correct arguments
given the system prompt and tool definitions. They call the LLM directly
(no LiveKit session) and use DeepEval metrics for assertion.

Run: pytest tests/agent/test_scenarios.py -v -m eval
Requires: OPENAI_API_KEY (or EVAL_API_KEY + EVAL_MODEL + EVAL_BASE_URL)
"""

import json
import os

import pytest

from deepeval import assert_test
from deepeval.metrics import ArgumentCorrectnessMetric, ToolCorrectnessMetric
from deepeval.test_case import LLMTestCase
from deepeval.test_case import ToolCall as DeepEvalToolCall

from .test_helpers import run_scenario

# All available tools — passed to ToolCorrectnessMetric so it can
# assess selection optimality across the full tool set.
AVAILABLE_TOOLS = [
    DeepEvalToolCall(name="list_newsletters"),
    DeepEvalToolCall(name="fetch_newsletter"),
    DeepEvalToolCall(name="fetch_listing_article"),
    DeepEvalToolCall(name="read_user_article"),
    DeepEvalToolCall(name="save_note"),
    DeepEvalToolCall(name="index_content"),
    DeepEvalToolCall(name="recall"),
    DeepEvalToolCall(name="set_preference"),
]

# Skip all eval tests if no API key
pytestmark = [
    pytest.mark.eval,
    pytest.mark.skipif(
        not os.getenv("OPENAI_API_KEY") and not os.getenv("EVAL_API_KEY"),
        reason="No LLM API key set (OPENAI_API_KEY or EVAL_API_KEY)",
    ),
]


# --- Helpers ---


def _tool_calls_to_deepeval(tool_calls) -> list[DeepEvalToolCall]:
    """Convert our ToolCall objects to DeepEval ToolCall format."""
    result = []
    for tc in tool_calls:
        try:
            args = json.loads(tc.arguments) if tc.arguments else {}
        except json.JSONDecodeError:
            args = {}
        result.append(DeepEvalToolCall(name=tc.name, input_parameters=args))
    return result


# --- POC Scenario: Newsletter name routing ---


@pytest.mark.asyncio
async def test_newsletter_name_routes_to_list_newsletters(
    system_prompt: str, all_tools: list
):
    """When user asks for TLDR, agent should call list_newsletters (not recall)."""
    user_input = "show me TLDR"

    response = await run_scenario(
        system_prompt=system_prompt,
        tools=all_tools,
        turns=[{"role": "user", "content": user_input}],
    )

    tools_called = _tool_calls_to_deepeval(response.tool_calls)

    test_case = LLMTestCase(
        input=user_input,
        actual_output=response.text or "",
        expected_tools=[
            DeepEvalToolCall(name="list_newsletters"),
        ],
        tools_called=tools_called,
    )

    tool_correctness = ToolCorrectnessMetric(
        available_tools=AVAILABLE_TOOLS,
        should_exact_match=True,
    )
    argument_correctness = ArgumentCorrectnessMetric()

    assert_test(test_case, [tool_correctness, argument_correctness])
