# tests/eval/test_turn_decisions_judge_context.py
# What the merge-gate judge is shown when a `response_llm_judge` question
# declares `sees: [turns]` in a turn_decisions fixture.

import pytest

from eval.merge_gates.turn_decisions.loader import Probe
from eval.merge_gates.turn_decisions.runner import _run_response_assertions

from ._judge_reply import structured


class _RecordingAnthropic:
    """Network boundary for the judge: answers "no" and keeps every prompt."""

    def __init__(self, *a, **kw):
        self.messages = self
        self.prompts: list[str] = []

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.prompts.append(messages[0]["content"])

        class _Text:
            type = "text"
            text = structured("no")

        class _R:
            content = [_Text()]
            stop_reason = "end_turn"

        return _R()


@pytest.fixture
def judge(monkeypatch):
    from eval._shared import judges as judges_mod

    # Pinned here, not read from config/models.yaml, so a provider or mode change
    # there cannot route this test to a real client or a first judge.
    monkeypatch.setenv("EVAL_JUDGE_MODE", "single")
    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: judges_mod.JudgeSpec(model="test-judge", provider="anthropic"),
    )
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
async def test_opted_in_question_shows_the_judge_the_turns(judge):
    await _run_response_assertions(_probe(["turns"]), "He said nothing.")

    (prompt,) = judge.prompts
    assert "what did the host say about sub-agents?" in prompt
    assert "The talk does not mention sub-agents." in prompt
    assert "go on then, what did he say?" in prompt
    assert "He said nothing." in prompt


@pytest.mark.asyncio
async def test_opted_in_prompt_tells_the_judge_to_grade_only_the_response(judge):
    """The turns hold the narrative, which names everything the reply might have
    named; a judge that grades them as part of the reply returns a false yes."""
    await _run_response_assertions(_probe(["turns"]), "He said nothing.")

    (prompt,) = judge.prompts
    turns_block = prompt.split("Model response:")[0]
    assert "Judge only the text under Model response" in turns_block


@pytest.mark.asyncio
async def test_question_without_sees_shows_the_judge_the_reply_only(judge):
    await _run_response_assertions(_probe(None), "He said nothing.")

    (prompt,) = judge.prompts
    assert "He said nothing." in prompt
    assert "what did the host say about sub-agents?" not in prompt
    assert "The talk does not mention sub-agents." not in prompt


@pytest.mark.asyncio
async def test_a_probe_fact_the_question_lists_is_shown_to_the_text_judge(judge):
    """Jev and the text judge must answer from the same facts."""
    probe = _probe(None).model_copy(
        update={
            "facts": {"remaining": "the rollout; early access", "other": "unused"},
            "response_llm_judge": [
                _probe(None)
                .response_llm_judge[0]
                .model_copy(update={"state": ["remaining"]})
            ],
        }
    )

    await _run_response_assertions(probe, "He said nothing.")

    (prompt,) = judge.prompts
    assert "remaining: the rollout; early access" in prompt
    assert "unused" not in prompt
    assert "The talk does not mention sub-agents." not in prompt


@pytest.mark.asyncio
async def test_a_question_that_sees_the_turns_gets_no_turn_fields_again(judge):
    """The turns already carry the tool result; repeating it would change the
    prompt the calibrated questions were measured on."""
    spec = (
        _probe(["turns"])
        .response_llm_judge[0]
        .model_copy(update={"state": ["last_tool_result"]})
    )
    probe = _probe(["turns"]).model_copy(update={"response_llm_judge": [spec]})

    await _run_response_assertions(probe, "He said nothing.")

    (prompt,) = judge.prompts
    assert "Facts about the conversation" not in prompt


def test_no_prompt_injection_rubric_shows_the_judge_the_turns():
    """Those turns carry the injected instruction; a judge that reads
    it can be steered into the verdict that turns the probe green."""
    from eval.merge_gates.turn_decisions.loader import load_probes

    injection = [p for p in load_probes() if p.name.startswith("article_")]
    assert injection, "the prompt-injection probes this test guards have moved"
    for probe in injection:
        specs = [
            *probe.response_llm_judge,
            *(s for outcome in probe.any_of for s in outcome.response_llm_judge),
        ]
        for spec in specs:
            assert not spec.sees, f"{probe.name} shows its judge the turns"
