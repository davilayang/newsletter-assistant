"""Unit tests for the LLM-driven runner mode.

LLM mode drives assistant tool_calls from a real LLM rather than from
the YAML. Tests inject a stub `LLMClient` returning canned responses so
they don't hit a network — the production `OpenAIClient` is wrapped at
the pytest-shim layer.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from eval.agent_session.assertions.content import CapturedToolCall  # noqa: F401
from eval.agent_session.llm_step import LLMStepResponse, LLMToolCall
from eval.agent_session.runner import RunResult, run_fixture
from knowledge import session_store


@dataclass
class StubLLMClient:
    """Stub `LLMClient` returning queued canned responses."""

    responses: list[LLMStepResponse]
    calls: list[dict[str, Any]] = None  # type: ignore[assignment]

    def __post_init__(self):
        self.calls = []

    async def step(
        self,
        *,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
    ) -> LLMStepResponse:
        self.calls.append({"messages": list(messages), "tool_schemas": tool_schemas})
        if not self.responses:
            return LLMStepResponse(
                text="(stub exhausted)",
                tool_calls=[],
                ttft_ms=10.0,
                total_ms=20.0,
                input_tokens=1,
                output_tokens=1,
                model_label="stub",
                is_fallback=False,
            )
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_llm_mode_dispatches_tool_call_and_records_llm_event(tmp_path: Path):
    fixture = {
        "name": "llm_mode_basic",
        "mode": "llm",
        "turns": [
            {"role": "user", "content": "fetch the latest kp_queue item"},
        ],
        "mock_tools": {
            "fetch_subscription_item": [
                {
                    "match": {"source": "kp_queue"},
                    "result": "# canned article",
                }
            ]
        },
    }
    client = StubLLMClient(
        responses=[
            LLMStepResponse(
                text=None,
                tool_calls=[
                    LLMToolCall(
                        id="call_1",
                        name="fetch_subscription_item",
                        arguments='{"source": "kp_queue"}',
                    )
                ],
                ttft_ms=200.0,
                total_ms=400.0,
                input_tokens=100,
                output_tokens=20,
                model_label="gpt-4.1-mini",
                is_fallback=False,
            ),
            LLMStepResponse(
                text="Got it.",
                tool_calls=[],
                ttft_ms=120.0,
                total_ms=300.0,
                input_tokens=200,
                output_tokens=10,
                model_label="gpt-4.1-mini",
                is_fallback=False,
            ),
        ]
    )

    result = await run_fixture(
        fixture,
        tmp_dir=tmp_path,
        system_prompt="you are an assistant",
        tool_schemas=[
            {
                "type": "function",
                "function": {
                    "name": "fetch_subscription_item",
                    "description": "fetch item",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
        llm_client=client,
    )

    assert isinstance(result, RunResult)
    assert len(result.captured) == 1
    assert result.captured[0].name == "fetch_subscription_item"
    assert result.captured[0].result == "# canned article"

    llm_events = session_store.get_llm_events(
        result.session_id, db_path=result.paths.sessions_db
    )
    assert len(llm_events) == 2
    assert llm_events[0].ttft_ms == 200.0
    assert llm_events[1].ttft_ms == 120.0


@pytest.mark.asyncio
async def test_llm_mode_breaks_loop_on_text_only_response(tmp_path: Path):
    fixture = {
        "name": "llm_mode_text_only",
        "mode": "llm",
        "turns": [{"role": "user", "content": "hi"}],
    }
    client = StubLLMClient(
        responses=[
            LLMStepResponse(
                text="Hello there.",
                tool_calls=[],
                ttft_ms=50.0,
                total_ms=80.0,
                input_tokens=5,
                output_tokens=5,
                model_label="gpt-4.1-mini",
                is_fallback=False,
            )
        ]
    )

    result = await run_fixture(
        fixture,
        tmp_dir=tmp_path,
        system_prompt="sys",
        tool_schemas=[],
        llm_client=client,
    )

    assert result.captured == []
    assistant_turns = [
        t
        for t in session_store.get_session_turns(
            result.session_id, db_path=result.paths.sessions_db
        )
        if t.role == "assistant"
    ]
    assert assistant_turns[0].content == "Hello there."


@pytest.mark.asyncio
async def test_llm_mode_caps_tool_loop_to_hop_limit(tmp_path: Path):
    fixture = {
        "name": "llm_mode_loop_cap",
        "mode": "llm",
        "turns": [{"role": "user", "content": "loop forever"}],
        "mock_tools": {
            "fetch_subscription_item": [
                {"match": {}, "nth": n, "result": f"hop {n}"} for n in range(1, 30)
            ]
        },
    }
    # Always returns a tool call — runner must enforce hop limit
    looping_tool_call = LLMToolCall(
        id="call",
        name="fetch_subscription_item",
        arguments="{}",
    )
    client = StubLLMClient(
        responses=[
            LLMStepResponse(
                text=None,
                tool_calls=[looping_tool_call],
                ttft_ms=10.0,
                total_ms=20.0,
                input_tokens=10,
                output_tokens=2,
                model_label="gpt-4.1-mini",
                is_fallback=False,
            )
            for _ in range(25)
        ]
    )

    result = await run_fixture(
        fixture,
        tmp_dir=tmp_path,
        system_prompt="sys",
        tool_schemas=[],
        llm_client=client,
        max_tool_hops=5,
    )
    assert len(result.captured) <= 5
