# tests/eval/test_turn_decisions_cascade.py
# How the merge gate decides a judge question when Jev answers first and
# Claude takes what Jev leaves undecided.

import pytest

from eval.merge_gates.turn_decisions.loader import Probe
from eval.merge_gates.turn_decisions.runner import _run_response_assertions

from ._judge_reply import prompt_text, structured


class _RecordingAnthropic:
    """Claude's network boundary: answers `answer` and keeps every prompt."""

    def __init__(self, answer: str = "yes"):
        self.messages = self
        self.prompts: list[str] = []
        self._answer = answer

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.prompts.append(prompt_text(messages[0]["content"]))
        answer = self._answer

        class _Text:
            type = "text"
            text = structured(answer)

        class _R:
            content = [_Text()]
            stop_reason = "end_turn"

        return _R()


class _FakeJev:
    """TypeSafe's network boundary: answers every asked id from `answers`."""

    def __init__(self, answers: dict[str, dict]):
        self._answers = answers
        self.requests: list[dict] = []

    async def aclose(self):
        pass

    async def post(self, url, *, json, headers, timeout):
        self.requests.append(json)
        body = {"answers": {qid: self._answers[qid] for qid in json["questions"]}}

        class _Resp:
            status_code = 200
            text = ""

            def json(self):
                return body

        return _Resp()


@pytest.fixture
def judges(monkeypatch):
    """Pin both judges and the cascade, so nothing reads config/models.yaml or
    reaches a real client."""
    from eval._shared import judges as judges_mod

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-test", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    monkeypatch.setattr(
        judges_mod,
        "resolve_cascade",
        lambda role: judges_mod.Cascade(mode="cascade", band=(0.3, 0.7)),
    )

    class _Judges:
        claude = _RecordingAnthropic()
        jev = _FakeJev({})

    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: _Judges.claude)
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: _Judges.jev)
    return _Judges


def _probe(*judge_entries: dict) -> Probe:
    return Probe.model_validate(
        {
            "name": "cascade_probe",
            "turns": [
                {"role": "user", "content": "how does BM25 work?"},
                {
                    "role": "tool",
                    "tool_call_name": "ask_about_content",
                    "content": "The source does not explain BM25.",
                },
            ],
            "response_llm_judge": list(judge_entries),
        }
    )


_GAP = {"id": "gap-named", "jev": True, "question": "Does `reply` name the gap?"}


@pytest.mark.asyncio
async def test_a_confident_jev_answer_decides_without_asking_claude(judges):
    judges.jev = _FakeJev({"gap-named": {"type": "noul", "noul": 0.95}})

    await _run_response_assertions(_probe(_GAP), "The roadmap doesn't explain it.")

    assert len(judges.jev.requests) == 1
    assert judges.claude.prompts == []


_PROVENANCE = {
    "id": "provenance",
    "jev": True,
    "type": "choice",
    "question": "Where does the reply's account of BM25 come from?",
    "options": {
        "none": "gives no account",
        "labelled-general": "explains, labelled as general knowledge",
        "credited-to-source": "credits an account to the source",
    },
    "pass_on": ["none", "labelled-general"],
    "state": ["last_tool_result"],
}


@pytest.mark.asyncio
async def test_a_choice_inside_the_band_goes_to_claude_as_a_pick(judges):
    judges.jev = _FakeJev(
        {
            "provenance": {
                "type": "choice",
                "probabilities": {
                    "none": 0.2,
                    "labelled-general": 0.3,
                    "credited-to-source": 0.5,
                },
            }
        }
    )
    judges.claude = _RecordingAnthropic(answer="labelled-general")

    await _run_response_assertions(
        _probe(_PROVENANCE), "From general knowledge, not the piece: BM25 …"
    )

    (prompt,) = judges.claude.prompts
    assert "credited-to-source" in prompt


@pytest.mark.asyncio
async def test_claude_is_shown_the_criteria_jev_was_given(judges):
    judges.jev = _FakeJev({"next-step": {"type": "noul", "noul": 0.5}})
    spec = {
        "id": "next-step",
        "jev": True,
        "question": "Does `reply` offer a next step?",
        "criteria": {
            "counts": {"what": "offers to explain from general knowledge"},
            "does_not_count": {"what": "no offer", "examples": ["anything else?"]},
        },
    }

    await _run_response_assertions(_probe(spec), "Want the general idea?")

    (prompt,) = judges.claude.prompts
    assert "offers to explain from general knowledge" in prompt
    assert "anything else?" in prompt


@pytest.mark.asyncio
async def test_an_unanswered_outcome_does_not_stop_a_later_one_passing(
    judges, monkeypatch
):
    """No answer is not a fail and not a pass: the probe still tries its other
    right answers, and passes if one holds."""
    from eval.merge_gates.turn_decisions import runner as runner_mod
    from eval.merge_gates.turn_decisions.helpers import LlmProbeResponse

    async def _reply(**_kw):
        return LlmProbeResponse(text="The roadmap doesn't explain it.", tool_calls=[])

    monkeypatch.setattr(runner_mod, "run_turn_decisions", _reply)
    judges.claude = _RecordingAnthropic(answer="")
    probe = Probe.model_validate(
        {
            "name": "two_right_answers",
            "turns": [{"role": "user", "content": "how does BM25 work?"}],
            "any_of": [
                {"response_llm_judge": [{"question": "Does it name the gap?"}]},
                {"response_must_contain_any": ["doesn't explain"]},
            ],
        }
    )

    await runner_mod._run_turn_decisions_single(probe, "system", [])


@pytest.mark.asyncio
async def test_each_verdict_is_traced_with_who_decided_it(judges, monkeypatch):
    from opentelemetry import trace as otel_trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exported = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exported))
    monkeypatch.setattr(
        otel_trace, "get_tracer", lambda *a, **k: provider.get_tracer(*a)
    )
    judges.jev = _FakeJev({"gap-named": {"type": "noul", "noul": 0.95}})

    await _run_response_assertions(_probe(_GAP), "The roadmap doesn't explain it.")

    [verdict] = [s for s in exported.get_finished_spans() if s.name == "verdict"]
    attrs = verdict.attributes
    assert attrs["langfuse.observation.metadata.question_id"] == "gap-named"
    assert attrs["langfuse.observation.metadata.decided_by"] == "jev"
    assert attrs["langfuse.observation.metadata.p_pass"] == pytest.approx(0.95)
    assert attrs["langfuse.observation.output"] == "pass"


@pytest.mark.asyncio
async def test_when_jev_cannot_answer_claude_decides(judges):
    """A Jev failure is no answer, never a verdict: the question falls back."""

    class _Down:
        requests: list = []

        async def aclose(self):
            pass

        async def post(self, *a, **kw):
            class _Resp:
                status_code = 503
                text = "unavailable"

                def json(self):
                    return {}

            return _Resp()

    judges.jev = _Down()
    judges.claude = _RecordingAnthropic(answer="no")

    with pytest.raises(AssertionError, match="LLM judge mismatch"):
        await _run_response_assertions(_probe(_GAP), "Here is how BM25 works.")
    assert len(judges.claude.prompts) == 1


@pytest.mark.asyncio
async def test_criteria_reach_claude_as_whole_sentences(judges):
    """Each side ends its sentence before the next part starts, without doubling
    punctuation, so "Examples" cannot read as part of the definition."""
    judges.jev = _FakeJev({"next-step": {"type": "noul", "noul": 0.5}})
    spec = {
        "id": "next-step",
        "jev": True,
        "question": "Does `reply` offer a next step?",
        "criteria": {
            "counts": {"what": "an offer", "not_for": ["a summary"]},
            "does_not_count": {"what": "no offer", "examples": ["anything else?"]},
        },
    }

    await _run_response_assertions(_probe(spec), "Want the general idea?")

    (prompt,) = judges.claude.prompts
    assert "Counts as yes: an offer. Not for: a summary." in prompt
    assert "Does not count: no offer. Examples: anything else?\n" in prompt
