# tests/eval/test_judging_chain.py
# How a JudgeChain decides an outcome's judge questions: batched judges first,
# each seeing only what the earlier ones left undecided, then one result per
# question in order, with the fallback judge asked only for what is still
# undecided and only when the caller reads that result.

import ast
import inspect

import pytest

# Skips until node N2 builds the chain, so the suite collects before then (N1
# creates the module with the schema only). N2's acceptance requires every test
# here to pass, so a skip is never green.
judging = pytest.importorskip("eval._shared.judging")
if not hasattr(judging, "JudgeChain"):
    pytest.skip("JudgeChain not built yet (node N2)", allow_module_level=True)
JudgeChain = judging.JudgeChain
QuestionSpec = judging.QuestionSpec
Result = judging.Result
TurnsView = judging.TurnsView

_TURNS = TurnsView(last_tool_result="source", last_user_message="user", rendered="r")


def _q(text: str, qid: str | None = None) -> QuestionSpec:
    return QuestionSpec.model_validate({"question": text, "id": qid})


class _Batch:
    """A batched judge: decides the keys in `decides` (None = abstains) among
    the questions it is given, and records which keys it was given."""

    def __init__(self, decides: dict[int, bool | None], name: str = "batch"):
        self._decides = decides
        self._name = name
        self.given: list[list[int]] = []

    async def decide_batch(self, questions, turns, reply):
        self.given.append(sorted(questions))
        return {
            key: Result(
                key=key,
                question_id=questions[key].id,
                decision=self._decides[key],
                decided_by=self._name if self._decides[key] is not None else None,
                error=None if self._decides[key] is not None else "abstained",
            )
            for key in questions
            if key in self._decides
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


async def _all(chain, questions) -> list:
    return [r async for r in chain.results(questions, _TURNS, "reply")]


@pytest.mark.asyncio
async def test_results_come_in_question_order_keyed_by_position():
    chain = JudgeChain(
        batch=[_Batch({1: True})], fallback=_Fallback({0: False, 2: True})
    )

    results = await _all(chain, [_q("a"), _q("b"), _q("c")])

    assert [r.key for r in results] == [0, 1, 2]
    assert [r.decided_by for r in results] == ["fallback", "batch", "fallback"]


@pytest.mark.asyncio
async def test_each_batch_stage_runs_once_for_the_whole_outcome():
    first, second = _Batch({}), _Batch({})
    chain = JudgeChain(batch=[first, second], fallback=_Fallback({0: True, 1: True}))

    await _all(chain, [_q("a"), _q("b")])

    assert len(first.given) == 1 and len(second.given) == 1


@pytest.mark.asyncio
async def test_a_later_stage_sees_only_what_earlier_stages_left_undecided():
    first = _Batch({0: True}, name="first")
    second = _Batch({0: False, 1: True, 2: None}, name="second")
    chain = JudgeChain(batch=[first, second], fallback=_Fallback({2: True}))

    results = await _all(chain, [_q("a"), _q("b"), _q("c")])

    assert second.given == [[1, 2]]
    assert [r.decided_by for r in results] == ["first", "second", "fallback"]


@pytest.mark.asyncio
async def test_the_first_decision_wins_and_keys_stay_stable_across_stages():
    first = _Batch({1: False}, name="first")
    second = _Batch({0: True, 2: True}, name="second")
    chain = JudgeChain(batch=[first, second], fallback=_Fallback({}))

    results = await _all(chain, [_q("a"), _q("b"), _q("c")])

    assert [(r.key, r.decision, r.decided_by) for r in results] == [
        (0, True, "second"),
        (1, False, "first"),
        (2, True, "second"),
    ]


@pytest.mark.asyncio
async def test_an_explicit_abstention_goes_to_the_fallback():
    """A Result with decision None is undecided, same as no result at all."""
    fallback = _Fallback({0: True})
    chain = JudgeChain(batch=[_Batch({0: None})], fallback=fallback)

    (result,) = await _all(chain, [_q("a")])

    assert fallback.asked == [0]
    assert result.decided_by == "fallback"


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
    assert result.decided_by is None
    assert result.error == "no answer"


@pytest.mark.asyncio
async def test_two_questions_without_ids_do_not_collide():
    chain = JudgeChain(batch=[], fallback=_Fallback({0: True, 1: False}))

    results = await _all(chain, [_q("a"), _q("b")])

    assert [r.decision for r in results] == [True, False]


class _Raising:
    """A batched judge whose provider is down."""

    async def decide_batch(self, questions, turns, reply):
        raise RuntimeError("provider down")


@pytest.mark.asyncio
async def test_a_stage_that_raises_abstains_and_the_chain_carries_on():
    """An outage in one stage leaves its questions to the next, with the reason."""
    fallback = _Fallback({0: True})
    chain = JudgeChain(batch=[_Raising()], fallback=fallback)

    (result,) = await _all(chain, [_q("a")])

    assert fallback.asked == [0]
    assert result.decided_by == "fallback"
    (earlier,) = result.earlier
    assert earlier.decision is None
    assert "provider down" in earlier.error


@pytest.mark.asyncio
async def test_no_later_stage_runs_once_nothing_is_pending():
    second = _Batch({})
    chain = JudgeChain(
        batch=[_Batch({0: True, 1: False}), second], fallback=_Fallback({})
    )

    await _all(chain, [_q("a"), _q("b")])

    assert second.given == []


@pytest.mark.asyncio
async def test_a_later_decision_keeps_the_earlier_attempts():
    """Jev's probability and reason stay visible after Claude decides in the band."""

    class _Unsure:
        async def decide_batch(self, questions, turns, reply):
            return {
                k: Result(
                    key=k,
                    question_id=q.id,
                    decision=None,
                    decided_by=None,
                    p_pass=0.55,
                    raw={"p_yes": 0.55},
                    error="inside the band",
                )
                for k, q in questions.items()
            }

    chain = JudgeChain(batch=[_Unsure()], fallback=_Fallback({0: True}))

    (result,) = await _all(chain, [_q("a")])

    assert result.decided_by == "fallback"
    (earlier,) = result.earlier
    assert earlier.p_pass == 0.55
    assert earlier.error == "inside the band"


def test_a_result_with_a_decider_but_no_decision_is_rejected():
    with pytest.raises(ValueError):
        Result(key=0, question_id=None, decision=None, decided_by="someone")
    with pytest.raises(ValueError):
        Result(key=0, question_id=None, decision=True, decided_by=None)


class _JevClient:
    def __init__(self):
        self.requests: list[dict] = []

    async def post(self, url, *, json, headers, timeout):
        self.requests.append(json)
        body = {
            "answers": {q: {"type": "noul", "noul": 0.9} for q in json["questions"]}
        }

        class _Resp:
            status_code = 200
            text = ""

            def json(self):
                return body

        return _Resp()


@pytest.mark.asyncio
async def test_jev_is_sent_only_the_questions_marked_for_it(monkeypatch):
    from eval._shared import judges as judges_mod

    client = _JevClient()
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: client)
    jev = judging.JevJudge(
        judges_mod.JudgeSpec(model="jev-test", provider="typesafe"), band=(0.3, 0.7)
    )
    questions = {
        0: QuestionSpec.model_validate({"id": "a", "jev": True, "question": "A?"}),
        1: QuestionSpec.model_validate({"id": "b", "question": "B?"}),
    }

    results = await jev.decide_batch(questions, _TURNS, "reply")

    (request,) = client.requests
    assert list(request["questions"]) == ["a"]
    assert set(results) == {0}


@pytest.mark.asyncio
async def test_jev_refuses_two_questions_with_one_id(monkeypatch):
    """Jev keys its answers by id; a shared id would let one answer stand for both."""
    from eval._shared import judges as judges_mod

    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: _JevClient())
    jev = judging.JevJudge(
        judges_mod.JudgeSpec(model="jev-test", provider="typesafe"), band=(0.3, 0.7)
    )
    questions = {
        0: QuestionSpec.model_validate({"id": "a", "jev": True, "question": "A?"}),
        1: QuestionSpec.model_validate({"id": "a", "jev": True, "question": "B?"}),
    }

    with pytest.raises(ValueError, match="a"):
        await jev.decide_batch(questions, _TURNS, "reply")


def _fake_specs(monkeypatch, mode: str, first_provider: str = "typesafe"):
    from eval._shared import judges as judges_mod

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="first-test", provider=first_provider
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    monkeypatch.setattr(
        judges_mod,
        "resolve_cascade",
        lambda role: judges_mod.Cascade(
            mode=mode, band=(0.3, 0.7) if mode == "cascade" else None
        ),
    )


def test_build_chain_uses_only_the_declared_judge_in_claude_mode(monkeypatch):
    _fake_specs(monkeypatch, "claude")

    chain = judging.build_chain("merge_gates")

    assert chain.batch == []
    assert isinstance(chain.fallback, judging.TextJudge)
    assert chain.fallback.spec.model == "claude-test"


def test_build_chain_puts_the_declared_first_judge_ahead_in_cascade_mode(monkeypatch):
    _fake_specs(monkeypatch, "cascade")

    chain = judging.build_chain("merge_gates")

    (first,) = chain.batch
    assert isinstance(first, judging.JevJudge)
    assert first.spec.model == "first-test"
    assert first.band == (0.3, 0.7)
    assert chain.fallback.spec.model == "claude-test"


def test_judging_imports_no_surface():
    """The shared judging layer must not depend on the surfaces that use it."""
    # Every dotted part of every import, absolute or relative (`from ..x import y`
    # gives module "x" at level 2) and including imported names, so a surface
    # cannot come back in under a relative path or as `from .. import x`.
    tree = ast.parse(inspect.getsource(judging))
    parts: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            parts.update((node.module or "").split("."))
            parts.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts.update(alias.name.split("."))
    surfaces = {"merge_gates", "grader_validation", "session_scores"}
    assert not parts & surfaces, sorted(parts & surfaces)
