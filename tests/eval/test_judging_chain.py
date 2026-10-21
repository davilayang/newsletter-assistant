# tests/eval/test_judging_chain.py
# How a JudgeChain decides an outcome's judge questions: batched judges first,
# then one result per question in order, with the fallback judge asked only for
# what the batch left undecided and only when the caller reads that result.

import pytest

# Skips until node N2 creates the module, so the suite collects before then.
# N2's acceptance requires every test here to pass, so a skip is never green.
judging = pytest.importorskip("eval._shared.judging")
JudgeChain = judging.JudgeChain
QuestionSpec = judging.QuestionSpec
Result = judging.Result
TurnsView = judging.TurnsView

_TURNS = TurnsView(last_tool_result="source", last_user_message="user", rendered="r")


def _q(text: str, qid: str | None = None, jev: bool = False) -> QuestionSpec:
    return QuestionSpec.model_validate({"question": text, "id": qid, "jev": jev})


class _Batch:
    """A batched judge that decides the keys in `decides` and counts its calls."""

    def __init__(self, decides: dict[int, bool]):
        self._decides = decides
        self.calls = 0

    async def decide_batch(self, questions, turns, reply):
        self.calls += 1
        return {
            key: Result(
                key=key, question_id=questions[key].id, decision=d, decided_by="batch"
            )
            for key, d in self._decides.items()
        }


class _Fallback:
    """A per-question judge answering from `answers` (None = no answer)."""

    def __init__(self, answers: dict[int, bool | None]):
        self._answers = answers
        self.asked: list[int] = []

    async def decide(self, question, key, turns, reply):
        self.asked.append(key)
        d = self._answers[key]
        return Result(
            key=key,
            question_id=question.id,
            decision=d,
            decided_by="fallback" if d is not None else None,
            error=None if d is not None else "no answer",
        )


async def _all(chain: JudgeChain, questions) -> list[Result]:
    return [r async for r in chain.results(questions, _TURNS, "reply")]


@pytest.mark.asyncio
async def test_results_come_in_question_order_keyed_by_position():
    chain = JudgeChain(
        batch=[_Batch({1: True})], fallback=_Fallback({0: False, 2: True})
    )
    questions = [_q("a"), _q("b"), _q("c")]

    results = await _all(chain, questions)

    assert [r.key for r in results] == [0, 1, 2]
    assert [r.decided_by for r in results] == ["fallback", "batch", "fallback"]


@pytest.mark.asyncio
async def test_the_batch_stage_runs_once_for_the_whole_outcome():
    batch = _Batch({})
    chain = JudgeChain(batch=[batch], fallback=_Fallback({0: True, 1: True}))

    await _all(chain, [_q("a"), _q("b")])

    assert batch.calls == 1


@pytest.mark.asyncio
async def test_the_fallback_is_asked_only_what_the_batch_left_undecided():
    fallback = _Fallback({0: True, 2: True})
    chain = JudgeChain(batch=[_Batch({1: False})], fallback=fallback)

    await _all(chain, [_q("a"), _q("b"), _q("c")])

    assert fallback.asked == [0, 2]


@pytest.mark.asyncio
async def test_a_caller_that_stops_reading_stops_the_fallback_calls():
    """The gate stops at its first failing question; a later judge must not run."""
    fallback = _Fallback({0: False, 1: True, 2: True})
    chain = JudgeChain(batch=[], fallback=fallback)

    async for result in chain.results([_q("a"), _q("b"), _q("c")], _TURNS, "reply"):
        if result.decision is False:
            break

    assert fallback.asked == [0]


@pytest.mark.asyncio
async def test_a_question_no_judge_answered_is_an_undecided_result_not_an_error():
    """Raising is the caller's choice: the gate raises, calibration records it."""
    chain = JudgeChain(batch=[], fallback=_Fallback({0: None}))

    (result,) = await _all(chain, [_q("a")])

    assert result.decision is None
    assert result.error == "no answer"


@pytest.mark.asyncio
async def test_two_questions_without_ids_do_not_collide():
    chain = JudgeChain(batch=[], fallback=_Fallback({0: True, 1: False}))

    results = await _all(chain, [_q("a"), _q("b")])

    assert [r.decision for r in results] == [True, False]


def test_build_chain_uses_only_the_declared_judge_in_claude_mode(monkeypatch):
    from eval._shared import judges as judges_mod
    from eval._shared.judging import TextJudge, build_chain

    monkeypatch.setattr(
        judges_mod, "resolve_cascade", lambda role: judges_mod.Cascade(mode="claude")
    )

    chain = build_chain("merge_gates")

    assert chain.batch == []
    assert isinstance(chain.fallback, TextJudge)


def test_build_chain_puts_jev_first_in_cascade_mode(monkeypatch):
    from eval._shared import judges as judges_mod
    from eval._shared.judging import JevJudge, TextJudge, build_chain

    monkeypatch.setattr(
        judges_mod,
        "resolve_cascade",
        lambda role: judges_mod.Cascade(mode="cascade", band=(0.3, 0.7)),
    )
    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: judges_mod.JudgeSpec(model=role, provider="typesafe"),
    )

    chain = build_chain("merge_gates")

    (first,) = chain.batch
    assert isinstance(first, JevJudge)
    assert first.band == (0.3, 0.7)
    assert isinstance(chain.fallback, TextJudge)
