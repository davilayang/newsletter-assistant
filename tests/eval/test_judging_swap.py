# tests/eval/test_judging_swap.py
# A new first judge, from a provider neither consumer knows, plugs into the
# merge gate and the trial harness through configuration and two registrations:
# the provider name in `core.judges.PROVIDERS` and one factory in
# `JUDGE_FACTORIES`. No edit to the runner or to calibrate. This is the
# acceptance for "swap in easy". The real resolvers run; only the loaded
# models.yaml and the network are faked.

import pytest

from eval._shared import judging

_MODELS = {
    "primary": {"model": "subject-model"},
    "sub_agent_primary": {"model": "subject-sub-model"},
    "judges": {
        "merge_gates": {
            "mode": "cascade",
            "judges": [
                {
                    "model": "fakeco-1",
                    "provider": "fakeco",
                    "thresholds": {"pass": 0.7, "fail": 0.3},
                },
                {"model": "claude-test", "provider": "anthropic"},
            ],
        }
    },
}


class _FakeCoJudge:
    """A batched judge from an imaginary provider: P(yes) 0.99 for everything.
    Its native answer is shaped nothing like Jev's, so a consumer reading
    `raw` instead of the normalized `p_yes` fails here."""

    def __init__(self, spec, band):
        self.spec = spec
        self.band = band
        self.calls = 0

    async def decide_batch(self, questions, turns, reply):
        self.calls += 1
        decides = self.band is not None
        return {
            key: judging.Result(
                key=key,
                question_id=q.id,
                decision=True if decides else None,
                decided_by="fakeco" if decides else None,
                attempted_by="fakeco",
                p_pass=0.99,
                p_yes=0.99,
                raw={"verdict": "affirmative", "confidence": 99},
            )
            for key, q in questions.items()
        }


@pytest.fixture
def fakeco(monkeypatch):
    import core.judges as core_judges

    from eval._shared import judges as judges_mod

    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.delenv("EVAL_JUDGE_MODE", raising=False)
    monkeypatch.setattr(core_judges, "load_models", lambda: _MODELS)
    monkeypatch.setattr(judges_mod, "load_models", lambda: _MODELS)
    monkeypatch.setattr(core_judges, "PROVIDERS", core_judges.PROVIDERS | {"fakeco"})

    made: list[_FakeCoJudge] = []

    def factory(spec, band):
        made.append(_FakeCoJudge(spec, band))
        return made[-1]

    monkeypatch.setitem(judging.JUDGE_FACTORIES, "fakeco", factory)

    class _NoClaude:
        def __init__(self, *a, **kw):
            self.messages = self

        async def create(self, **kw):
            raise AssertionError(
                "Claude must not be called when the first judge decides"
            )

    monkeypatch.setattr("anthropic.AsyncAnthropic", _NoClaude)
    return made


@pytest.mark.asyncio
async def test_the_gate_uses_a_configured_first_judge_without_edits(fakeco):
    from eval.merge_gates.turn_decisions.loader import Probe
    from eval.merge_gates.turn_decisions.runner import _run_response_assertions

    probe = Probe.model_validate(
        {
            "name": "swap_probe",
            "turns": [{"role": "user", "content": "how does BM25 work?"}],
            "response_llm_judge": [
                {"id": "gap-named", "jev": True, "question": "Does it name the gap?"}
            ],
        }
    )

    await _run_response_assertions(probe, "a reply")

    (judge,) = fakeco
    assert judge.calls == 1
    assert judge.spec.model == "fakeco-1"


@pytest.mark.asyncio
async def test_calibration_uses_a_configured_first_judge_without_edits(fakeco):
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named",
        "reply": "The roadmap only names BM25.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=2, arms={"jev"})

    assert result["jev_p_yes"] == [0.99, 0.99]
    assert result["jev_model"] == "fakeco-1"
    assert all(j.band is None for j in fakeco)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["leaves the question out", "raises no-answer"])
async def test_calibration_records_a_first_judge_that_gives_no_answer(
    fakeco, monkeypatch, how
):
    """A batched judge may answer a subset or abstain by raising; the trial
    records the row as unanswered instead of stopping."""
    from eval._shared.judges import JudgeDidNotAnswer
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    async def no_answer(self, questions, turns, reply):
        if how == "raises no-answer":
            raise JudgeDidNotAnswer("fakeco is down")
        return {}

    monkeypatch.setattr(_FakeCoJudge, "decide_batch", no_answer)
    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named",
        "reply": "The roadmap only names BM25.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=2, arms={"jev"})

    assert result["jev_p_yes"] == []
    assert result["jev_error"]
