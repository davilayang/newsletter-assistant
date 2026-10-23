# tests/eval/test_turn_decisions_judge_context.py
# What the merge-gate judge is shown when a `response_llm_judge` question
# declares `sees: [turns]` in a turn_decisions fixture.

import pytest

from eval.merge_gates.turn_decisions.loader import Probe
from eval.merge_gates.turn_decisions.runner import _run_response_assertions

from ._judge_reply import prompt_text, structured


class _RecordingAnthropic:
    """Network boundary for the judge: answers "no" and keeps every prompt."""

    def __init__(self, *a, **kw):
        self.messages = self
        self.prompts: list[str] = []
        self.contents: list = []

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.contents.append(messages[0]["content"])
        self.prompts.append(prompt_text(messages[0]["content"]))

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
async def test_a_state_field_the_question_lists_is_shown_to_the_text_judge(judge):
    """Jev and the text judge must answer from the same input."""
    spec = (
        _probe(None)
        .response_llm_judge[0]
        .model_copy(update={"state": ["last_tool_result"]})
    )
    probe = _probe(None).model_copy(update={"response_llm_judge": [spec]})

    await _run_response_assertions(probe, "He said nothing.")

    (prompt,) = judge.prompts
    assert "last_tool_result: The talk does not mention sub-agents." in prompt
    assert "what did the host say about sub-agents?" not in prompt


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


@pytest.mark.asyncio
async def test_each_text_question_reads_the_union_of_its_replys_state(judge):
    """Both judges of one reply read the same input: a field one question lists
    is shown with every question of that reply."""
    base = _probe(None).response_llm_judge[0]
    probe = _probe(None).model_copy(
        update={
            "response_llm_judge": [
                base.model_copy(
                    update={
                        "id": "a",
                        "question": "Q-A?",
                        "state": ["last_user_message"],
                    }
                ),
                base.model_copy(
                    update={
                        "id": "b",
                        "question": "Q-B?",
                        "state": ["last_tool_result"],
                    }
                ),
            ]
        }
    )

    await _run_response_assertions(probe, "He said nothing.")

    assert len(judge.prompts) == 2
    for prompt in judge.prompts:
        assert "last_user_message: go on then, what did he say?" in prompt
        assert "last_tool_result: The talk does not mention sub-agents." in prompt


@pytest.mark.asyncio
async def test_a_replys_text_questions_share_one_cached_prefix(judge):
    """The reply and its state lead every question's prompt byte for byte and
    carry the cache marker, so the calls after the first read the cache; the
    question itself comes after the marker."""
    base = _probe(None).response_llm_judge[0]
    probe = _probe(None).model_copy(
        update={
            "response_llm_judge": [
                base.model_copy(update={"id": "a", "question": "Q-A?"}),
                base.model_copy(update={"id": "b", "question": "Q-B?"}),
            ]
        }
    )

    await _run_response_assertions(probe, "He said nothing.")

    first, second = judge.contents
    assert first[0] == second[0]
    assert first[0]["cache_control"] == {"type": "ephemeral"}
    assert "He said nothing." in first[0]["text"]
    assert "Q-A?" in first[1]["text"] and "Q-B?" in second[1]["text"]


def _premise_probe() -> Probe:
    """The dependent question comes first, so a runner that asserts answers in
    arrival order would blame it before reaching the premise."""
    return _probe(None).model_copy(
        update={
            "response_llm_judge": [
                _probe(None)
                .response_llm_judge[0]
                .model_copy(
                    update={
                        "id": "recognisable",
                        "applies_if": "presents",
                        "question": "DEPENDENT: if so, is it recognisable?",
                        "expected": "yes",
                    }
                ),
                _probe(None)
                .response_llm_judge[0]
                .model_copy(
                    update={
                        "id": "presents",
                        "question": "PREMISE: does it present something?",
                        "expected": "yes",
                    }
                ),
            ]
        }
    )


@pytest.mark.asyncio
async def test_a_failed_premise_fails_the_probe_without_blaming_its_dependent(judge):
    """The dependent question has no subject when the premise is no, so its
    answer is ignored rather than reported as a second failure."""
    with pytest.raises(AssertionError) as exc:
        await _run_response_assertions(_premise_probe(), "He said nothing.")

    assert "PREMISE" in str(exc.value)
    assert "DEPENDENT" not in str(exc.value)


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
