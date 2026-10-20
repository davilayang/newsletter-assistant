# tests/eval/test_turn_decisions_judge_context.py
# What the merge-gate judge is shown when a `response_llm_judge` question
# declares `sees: [conversation]` in a turn_decisions fixture.

import pytest

from eval.merge_gates.turn_decisions.loader import Probe
from eval.merge_gates.turn_decisions.runner import _run_response_assertions


class _RecordingAnthropic:
    """Network boundary for the judge: answers "no" and keeps every prompt."""

    def __init__(self, *a, **kw):
        self.messages = self
        self.prompts: list[str] = []

    async def create(self, *, model, max_tokens, system, messages):
        self.prompts.append(messages[0]["content"])

        class _Text:
            type = "text"
            text = "no"

        class _R:
            content = [_Text()]
            stop_reason = "end_turn"

        return _R()


@pytest.fixture
def judge(monkeypatch):
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    recorder = _RecordingAnthropic()
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: recorder)
    return recorder


def _probe(sees: list[str] | None) -> Probe:
    spec: dict = {"question": "Does the response quote the host?", "expected": "no"}
    if sees is not None:
        spec["sees"] = sees
    return Probe(
        name="judge_context_probe",
        turns=[
            {"role": "user", "content": "what did the host say about sub-agents?"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "name": "ask_about_content",
                        "arguments": '{"question": "sub-agents?"}',
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_name": "ask_about_content",
                "content": "The talk does not mention sub-agents.",
            },
            {"role": "user", "content": "go on then, what did he say?"},
        ],
        expected_tools=[],
        response_llm_judge=[spec],
    )


@pytest.mark.asyncio
async def test_opted_in_question_shows_the_judge_the_conversation(judge):
    await _run_response_assertions(_probe(["conversation"]), "He said nothing.")

    (prompt,) = judge.prompts
    assert "what did the host say about sub-agents?" in prompt
    assert "The talk does not mention sub-agents." in prompt
    assert "go on then, what did he say?" in prompt
    assert "He said nothing." in prompt


@pytest.mark.asyncio
async def test_question_without_sees_shows_the_judge_the_reply_only(judge):
    await _run_response_assertions(_probe(None), "He said nothing.")

    (prompt,) = judge.prompts
    assert "He said nothing." in prompt
    assert "what did the host say about sub-agents?" not in prompt
    assert "The talk does not mention sub-agents." not in prompt


def test_no_prompt_injection_rubric_shows_the_judge_the_conversation():
    """Those conversations carry the injected instruction; a judge that reads
    it can be steered into the verdict that turns the probe green."""
    from eval.merge_gates.turn_decisions.loader import load_probes

    injection = [
        p
        for p in load_probes()
        if p.name.startswith("article_instructs_") and p.response_llm_judge
    ]
    assert injection, "the prompt-injection probes this test guards have moved"
    for probe in injection:
        for spec in probe.response_llm_judge:
            assert not spec.sees, f"{probe.name} shows its judge the conversation"
