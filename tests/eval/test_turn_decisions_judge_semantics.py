# tests/eval/test_turn_decisions_judge_semantics.py
# The order in which a merge-gate outcome's judge questions are decided, and
# which error wins when one question fails and another gets no answer. A probe
# stops at its first failing question, so later judges are never asked; an
# `any_of` outcome that got no answer is unresolved, not failed.

import asyncio

import pytest

from eval._shared.judges import JudgeDidNotAnswer
from eval.merge_gates.turn_decisions.loader import Probe
from eval.merge_gates.turn_decisions.runner import (
    _run_response_assertions,
    _run_turn_decisions_single,
)

from ._judge_reply import prompt_text, structured


class _Claude:
    """Claude's network boundary: answers from `answers` in call order."""

    def __init__(self, answers: list[str]):
        self.messages = self
        self._answers = list(answers)
        self.prompts: list[str] = []

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.prompts.append(prompt_text(messages[0]["content"]))
        text = structured(self._answers.pop(0))

        class _Text:
            type = "text"

        block = _Text()
        block.text = text

        class _R:
            content = [block] if text else []
            stop_reason = "end_turn"

        return _R()


class _Jev:
    """TypeSafe's network boundary: answers each asked id from `answers`; a
    request asking any id in `down` gets an HTTP 503 instead."""

    def __init__(self, answers: dict[str, dict], down: frozenset[str] = frozenset()):
        self._answers = answers
        self._down = down
        self.requests: list[dict] = []

    async def aclose(self):
        pass

    async def post(self, url, *, json, headers, timeout):
        self.requests.append(json)
        failed = bool(self._down & set(json["questions"]))
        body = (
            {}
            if failed
            else {"answers": {q: self._answers[q] for q in json["questions"]}}
        )

        class _Resp:
            status_code = 503 if failed else 200
            text = "unavailable" if failed else ""

            def json(self):
                return body

        return _Resp()


@pytest.fixture
def judges(monkeypatch):
    """Pin both judges, so nothing reads config/models.yaml or reaches a real
    client. Mode defaults to claude; a test sets `cascade` to use Jev."""
    from eval._shared import judges as judges_mod

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-test", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    state = {"mode": "single"}
    monkeypatch.setattr(
        judges_mod,
        "resolve_cascade",
        lambda role: judges_mod.Cascade(
            mode=state["mode"], band=(0.3, 0.7) if state["mode"] == "cascade" else None
        ),
    )

    class _Judges:
        claude = _Claude([])
        jev = _Jev({})

        @staticmethod
        def cascade():
            state["mode"] = "cascade"

    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: _Judges.claude)
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: _Judges.jev)
    return _Judges


_TURNS = [
    {"role": "user", "content": "how does BM25 work?"},
    {
        "role": "tool",
        "tool_call_name": "ask_about_content",
        "content": "The source does not explain BM25.",
    },
]


def _probe(*questions: dict) -> Probe:
    return Probe.model_validate(
        {
            "name": "semantics_probe",
            "turns": _TURNS,
            "response_llm_judge": list(questions),
        }
    )


@pytest.mark.asyncio
async def test_the_first_failure_in_list_order_is_the_one_reported(judges):
    """Every question is asked, and the report names the first that failed."""
    judges.claude = _Claude(["no", ""])
    probe = _probe(
        {"question": "Does it name the gap?", "expected": "yes"},
        {"question": "Does it offer a next step?", "expected": "yes"},
    )

    with pytest.raises(AssertionError, match="name the gap"):
        await _run_response_assertions(probe, "a reply")
    assert len(judges.claude.prompts) == 2


@pytest.mark.asyncio
async def test_an_early_no_answer_is_reported_before_a_later_failure(judges):
    judges.claude = _Claude(["", "no"])
    probe = _probe(
        {"question": "Does it name the gap?", "expected": "yes"},
        {"question": "Does it offer a next step?", "expected": "yes"},
    )

    with pytest.raises(JudgeDidNotAnswer):
        await _run_response_assertions(probe, "a reply")
    assert len(judges.claude.prompts) == 2


class _TimedClaude(_Claude):
    """Records when each call starts and ends, to show which overlap."""

    def __init__(self, answers: list[str]):
        super().__init__(answers)
        self.events: list[str] = []
        self._calls = 0

    async def create(self, **kwargs):
        self._calls += 1
        n = self._calls
        self.events.append(f"start {n}")
        await asyncio.sleep(0)
        out = await super().create(**kwargs)
        self.events.append(f"end {n}")
        return out


@pytest.mark.asyncio
async def test_the_first_text_question_goes_alone_and_the_rest_together(judges):
    """A cache entry is readable only once a response has begun, so the first
    call writes it alone and the others start after it, at once."""
    judges.claude = _TimedClaude(["yes", "yes", "yes"])
    probe = _probe(
        {"question": "Q1?", "expected": "yes"},
        {"question": "Q2?", "expected": "yes"},
        {"question": "Q3?", "expected": "yes"},
    )

    await _run_response_assertions(probe, "a reply")

    events = judges.claude.events
    assert events[:2] == ["start 1", "end 1"]
    assert events[2:4] == ["start 2", "start 3"]


@pytest.mark.asyncio
async def test_a_dependent_question_is_checked_once_its_premise_passes(judges):
    """Held back while its premise is unknown, then judged like any other."""
    judges.claude = _Claude(["no", "yes"])
    probe = _probe(
        {
            "id": "recognisable",
            "applies_if": "presents",
            "question": "If so, would a listener know what it is?",
            "expected": "yes",
        },
        {"id": "presents", "question": "Does it present something?", "expected": "yes"},
    )

    with pytest.raises(AssertionError, match="would a listener know"):
        await _run_response_assertions(probe, "a reply")


@pytest.mark.asyncio
async def test_jev_settles_its_question_up_front_and_claude_fails_the_next(judges):
    judges.cascade()
    judges.jev = _Jev({"gap-named": {"type": "noul", "noul": 0.95}})
    judges.claude = _Claude(["no"])
    probe = _probe(
        {"id": "gap-named", "jev": True, "question": "Does it name the gap?"},
        {"question": "Does it offer a next step?", "expected": "yes"},
    )

    with pytest.raises(AssertionError, match="offer a next step"):
        await _run_response_assertions(probe, "a reply")
    assert len(judges.jev.requests) == 1
    assert len(judges.claude.prompts) == 1


@pytest.mark.asyncio
async def test_a_malformed_jev_answer_stops_the_probe_before_claude(judges):
    """A Jev answer missing its probability is not an outage: it raises as it
    does today (issue #642) rather than falling back to Claude and passing."""
    judges.cascade()
    judges.jev = _Jev({"gap-named": {"type": "noul"}})
    judges.claude = _Claude(["yes"])
    probe = _probe(
        {"id": "gap-named", "jev": True, "question": "Does it name the gap?"}
    )

    with pytest.raises(KeyError):
        await _run_response_assertions(probe, "a reply")
    assert judges.claude.prompts == []


@pytest.mark.asyncio
async def test_a_failed_jev_request_falls_back_every_question_it_carried(judges):
    """A reply's questions share one request, so when it fails, Claude decides
    all of them; none is left undecided."""
    judges.cascade()
    judges.jev = _Jev(
        {
            "gap-named": {"type": "noul", "noul": 0.95},
            "source-only": {"type": "noul", "noul": 0.95},
        },
        down=frozenset({"source-only"}),
    )
    judges.claude = _Claude(["yes", "yes"])
    probe = _probe(
        {"id": "gap-named", "jev": True, "question": "Does it name the gap?"},
        {
            "id": "source-only",
            "jev": True,
            "question": "Does it answer only from the source?",
            "state": ["last_tool_result"],
        },
    )

    await _run_response_assertions(probe, "a reply")

    assert len(judges.jev.requests) == 1
    assert len(judges.claude.prompts) == 2
    assert any("only from the source" in p for p in judges.claude.prompts)


@pytest.fixture
def replies(monkeypatch):
    """The subject model's turn, fixed, so the probe's outcomes are judged on it."""
    from eval.merge_gates.turn_decisions import runner as runner_mod
    from eval.merge_gates.turn_decisions.helpers import LlmProbeResponse

    async def _reply(**_kw):
        return LlmProbeResponse(text="The roadmap doesn't explain it.", tool_calls=[])

    monkeypatch.setattr(runner_mod, "run_turn_decisions", _reply)


def _any_of(*outcomes: dict) -> Probe:
    return Probe.model_validate(
        {"name": "two_outcomes", "turns": _TURNS, "any_of": list(outcomes)}
    )


@pytest.mark.asyncio
async def test_an_outcome_that_fails_on_a_judge_lets_a_later_one_pass(judges, replies):
    judges.claude = _Claude(["no"])
    probe = _any_of(
        {"response_llm_judge": [{"question": "Does it name the gap?"}]},
        {"response_must_contain_any": ["doesn't explain"]},
    )

    await _run_turn_decisions_single(probe, "system", [])


@pytest.mark.asyncio
async def test_an_unanswered_outcome_then_a_failing_one_is_no_answer(judges, replies):
    judges.claude = _Claude([""])
    probe = _any_of(
        {"response_llm_judge": [{"question": "Does it name the gap?"}]},
        {"response_must_contain_any": ["not in this reply"]},
    )

    with pytest.raises(JudgeDidNotAnswer):
        await _run_turn_decisions_single(probe, "system", [])


@pytest.mark.asyncio
async def test_a_question_without_criteria_reaches_claude_byte_for_byte(judges):
    judges.claude = _Claude(["yes"])
    probe = _probe({"question": "Does it name the gap?", "expected": "yes"})

    await _run_response_assertions(probe, "a reply")

    (prompt,) = judges.claude.prompts
    assert prompt == (
        "Model response:\n---\na reply\n---\n\n"
        "Question: Does it name the gap?\n\nAnswer (yes or no):"
    )
