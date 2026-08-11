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

from eval.merge_gates.agent_session.assertions.content import (
    CapturedToolCall,  # noqa: F401
)
from eval.merge_gates.agent_session.llm_step import LLMStepResponse, LLMToolCall
from eval.merge_gates.agent_session.runner import RunResult, run_fixture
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
async def test_llm_mode_injects_topic_card_system_message_after_user_turn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """With `inject_topic_card` on, a fixture `topic_card:` block is composed
    and injected as a system message right after each user turn — mirroring
    production's per-turn `inject_per_turn`. The card is ephemeral (fed to the
    LLM, not persisted to sessions.db), so a should-retrieve routing eval can
    present the agent the same thin card production would. Flag-ON path — the
    injection is off by default in prod (0.46.7 card-ablation eval)."""
    monkeypatch.setattr("core.config.settings.inject_topic_card", True)
    fixture = {
        "name": "card_injection",
        "mode": "llm",
        "topic_card": {
            "title": "Sparse Attention via Block-wise Hashing",
            "core_mechanism": "LSH buckets queries to cut attention cost",
        },
        "turns": [{"role": "user", "content": "what does it do"}],
    }
    client = StubLLMClient(
        responses=[
            LLMStepResponse(
                text="It hashes queries.",
                tool_calls=[],
                ttft_ms=10.0,
                total_ms=20.0,
                input_tokens=5,
                output_tokens=5,
                model_label="stub",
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

    # What the LLM actually saw: system(prompt) → user → system(topic card)
    msgs = client.calls[0]["messages"]
    roles = [m["role"] for m in msgs]
    assert roles == ["system", "user", "system"], roles
    card_msg = msgs[-1]["content"]
    assert "Topic card:" in card_msg
    assert "LSH buckets queries to cut attention cost" in card_msg

    # Ephemeral: the card is not recorded as a session turn.
    turns = session_store.get_session_turns(
        result.session_id, db_path=result.paths.sessions_db
    )
    assert not any("Topic card:" in (t.content or "") for t in turns)


@pytest.mark.asyncio
async def test_llm_mode_injects_profile_card_after_topic_card(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """With `inject_topic_card` on, `inject_per_turn` appends BOTH a Topic Card
    and a Profile Card system message every turn, Topic before Profile. The
    harness must mirror that full per-turn contract — injecting Topic alone
    measures the harness, not the product. A fixture `profile_card:` block is
    composed and injected right after the Topic Card each user turn. Flag-ON
    path — both cards are off by default in prod (0.46.7 / profile-drop eval)."""
    monkeypatch.setattr("core.config.settings.inject_topic_card", True)
    monkeypatch.setattr("core.config.settings.inject_profile_card", True)
    fixture = {
        "name": "profile_injection",
        "mode": "llm",
        "topic_card": {"core_mechanism": "LSH buckets queries"},
        "profile_card": {"role": "engineer", "project": "AR headset"},
        "turns": [{"role": "user", "content": "what does it do"}],
    }
    client = StubLLMClient(
        responses=[
            LLMStepResponse(
                text="ok",
                tool_calls=[],
                ttft_ms=10.0,
                total_ms=20.0,
                input_tokens=5,
                output_tokens=5,
                model_label="stub",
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

    # system(prompt) → user → system(topic) → system(profile), in that order.
    msgs = client.calls[0]["messages"]
    roles = [m["role"] for m in msgs]
    assert roles == ["system", "user", "system", "system"], roles
    assert "Topic card:" in msgs[2]["content"]
    assert "User profile:" in msgs[3]["content"]
    assert "AR headset" in msgs[3]["content"]

    # Ephemeral: neither card is recorded as a session turn.
    turns = session_store.get_session_turns(
        result.session_id, db_path=result.paths.sessions_db
    )
    assert not any("User profile:" in (t.content or "") for t in turns)


@pytest.mark.asyncio
async def test_llm_mode_skips_topic_card_when_flag_off(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Default-off flag: even with a fixture `topic_card:` block, no Topic Card
    system message is injected — mirroring the new prod default. The Profile
    Card still injects. Keeps the harness tracking the live per-turn contract
    (card-off) so a fixture card can't silently diverge from production."""
    monkeypatch.setattr("core.config.settings.inject_topic_card", False)
    monkeypatch.setattr("core.config.settings.inject_profile_card", True)
    fixture = {
        "name": "card_off",
        "mode": "llm",
        "topic_card": {"core_mechanism": "LSH buckets queries"},
        "profile_card": {"role": "engineer"},
        "turns": [{"role": "user", "content": "what does it do"}],
    }
    client = StubLLMClient(
        responses=[
            LLMStepResponse(
                text="ok",
                tool_calls=[],
                ttft_ms=10.0,
                total_ms=20.0,
                input_tokens=5,
                output_tokens=5,
                model_label="stub",
                is_fallback=False,
            )
        ]
    )

    await run_fixture(
        fixture,
        tmp_dir=tmp_path,
        system_prompt="sys",
        tool_schemas=[],
        llm_client=client,
    )

    # system(prompt) → user → system(profile); no Topic Card system message.
    msgs = client.calls[0]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "system"]
    assert not any("Topic card:" in (m["content"] or "") for m in msgs)
    assert "User profile:" in msgs[-1]["content"]


@pytest.mark.asyncio
async def test_llm_mode_skips_profile_card_when_flag_off(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Default-off flag: even with a fixture `profile_card:` block, no Profile
    Card system message is injected — mirroring the new prod default. Guards the
    eval mirror's off-path so the harness can't silently diverge from production
    (which drops the profile every turn unless INJECT_PROFILE_CARD is set)."""
    monkeypatch.setattr("core.config.settings.inject_profile_card", False)
    fixture = {
        "name": "profile_off",
        "mode": "llm",
        "profile_card": {"role": "engineer", "project": "AR headset"},
        "turns": [{"role": "user", "content": "what does it do"}],
    }
    client = StubLLMClient(
        responses=[
            LLMStepResponse(
                text="ok",
                tool_calls=[],
                ttft_ms=10.0,
                total_ms=20.0,
                input_tokens=5,
                output_tokens=5,
                model_label="stub",
                is_fallback=False,
            )
        ]
    )

    await run_fixture(
        fixture,
        tmp_dir=tmp_path,
        system_prompt="sys",
        tool_schemas=[],
        llm_client=client,
    )

    # system(prompt) → user; no Profile Card system message appended.
    msgs = client.calls[0]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert not any("User profile:" in (m["content"] or "") for m in msgs)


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


# The step drives production's own LLM object, so the model, API surface,
# reasoning effort and kwargs come from config/models.yaml rather than being
# assembled here. Previously the harness built its own Chat Completions request
# and had to mirror production's settings by hand — which is how a wrong kwarg
# name and a dead transport both crashed every real session while this suite
# stayed green.
@pytest.mark.asyncio
async def test_step_drives_the_production_llm(monkeypatch):
    from eval.merge_gates.agent_session.llm_step import OpenAIClient

    captured = {}

    async def fake_run_turn(messages, *, tools, llm=None, **kw):
        from eval._shared.prod_llm import ProdToolCall, ProdTurnResult

        captured["messages"] = messages
        captured["tools"] = tools
        return ProdTurnResult(
            text=None,
            tool_calls=[ProdToolCall(name="recall", arguments="{}", call_id="c1")],
            ttft_ms=12.0,
            total_ms=34.0,
        )

    import eval._shared.prod_llm as mod

    monkeypatch.setattr(mod, "_llm_provider", lambda key: object())
    monkeypatch.setattr(mod, "run_turn", fake_run_turn)

    step = await OpenAIClient(model="gpt-5.6-luna", api_key="k").step(
        messages=[{"role": "user", "content": "what have I saved?"}], tool_schemas=[]
    )
    assert [t.name for t in step.tool_calls] == ["recall"]
    assert captured["messages"][-1]["content"] == "what have I saved?"


@pytest.mark.asyncio
async def test_step_reuses_one_llm_across_hops(monkeypatch):
    """Production holds ONE LLM instance for a session, which is what lets the
    Responses backend chain `previous_response_id` and send only new items on
    later hops. Building a fresh LLM per hop would measure a first-turn request
    shape on every turn."""
    from eval.merge_gates.agent_session.llm_step import OpenAIClient

    built = []

    def fake_provider(key):
        obj = object()
        built.append(obj)
        return obj

    seen = []

    async def fake_run_turn(messages, *, tools, llm=None, **kw):
        from eval._shared.prod_llm import ProdTurnResult

        seen.append(llm)
        return ProdTurnResult(text="ok", tool_calls=[], prompt_tokens=7)

    import eval._shared.prod_llm as mod

    monkeypatch.setattr(mod, "_llm_provider", fake_provider)
    monkeypatch.setattr(mod, "run_turn", fake_run_turn)

    client = OpenAIClient(model="gpt-5.6-luna", api_key="k")
    await client.step(messages=[{"role": "user", "content": "a"}], tool_schemas=[])
    await client.step(messages=[{"role": "user", "content": "b"}], tool_schemas=[])

    assert len(built) == 1, "a new LLM was built per hop"
    assert seen[0] is seen[1]


@pytest.mark.asyncio
async def test_step_reports_the_backend_that_actually_ran(monkeypatch):
    """model_label and token counts must come from the turn, not from
    constructor defaults — the backend is chosen inside run_turn from
    config/models.yaml, so reporting `self.model` can misattribute the run."""
    from eval.merge_gates.agent_session.llm_step import OpenAIClient

    async def fake_run_turn(messages, *, tools, llm=None, **kw):
        from eval._shared.prod_llm import ProdTurnResult

        return ProdTurnResult(
            text="ok",
            tool_calls=[],
            prompt_tokens=11,
            completion_tokens=5,
            model_label="openai/gpt-5.6-luna",
        )

    import eval._shared.prod_llm as mod

    monkeypatch.setattr(mod, "_llm_provider", lambda key: object())
    monkeypatch.setattr(mod, "run_turn", fake_run_turn)

    step = await OpenAIClient(model="ignored-constructor-value", api_key="k").step(
        messages=[{"role": "user", "content": "a"}], tool_schemas=[]
    )
    assert step.model_label == "openai/gpt-5.6-luna"
    assert step.output_tokens == 5
