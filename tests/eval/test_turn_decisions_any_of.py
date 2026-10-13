"""`any_of`: a probe whose next turn has two right answers passes on either.

Without it a probe must freeze one of two correct moves into the spec, or
assert only a ban and pass on silence. Each outcome is a full assertion set;
the probe passes when one of them holds.
"""

import pytest

from eval.merge_gates.turn_decisions import runner as runner_mod
from eval.merge_gates.turn_decisions.helpers import LlmProbeResponse, ToolCall
from eval.merge_gates.turn_decisions.loader import Probe
from eval.merge_gates.turn_decisions.runner import run_turn_decisions_test

LOOKUP = {
    "expected_tools": ["get_user_context"],
    "tool_argument_one_of": {"get_user_context": {"query": ["kos", "Knowledge OS"]}},
}
ASK = {"expected_tools": [], "response_must_contain_any": ["Knowledge OS"]}


def _probe(**fields) -> Probe:
    return Probe.model_validate(
        {"name": "p", "turns": [{"role": "user", "content": "hi"}], **fields}
    )


@pytest.fixture
def reply(monkeypatch):
    def set_reply(text=None, calls=()):
        async def _stub(**_kwargs):
            return LlmProbeResponse(
                text=text,
                tool_calls=[ToolCall(name=n, arguments=a) for n, a in calls],
            )

        monkeypatch.setattr(runner_mod, "run_turn_decisions", _stub)

    return set_reply


async def _run(probe: Probe) -> None:
    await run_turn_decisions_test(probe, "sys", [])


async def test_passes_on_the_second_outcome(reply) -> None:
    reply(text="Did you mean Knowledge OS?")
    await _run(_probe(any_of=[LOOKUP, ASK]))


async def test_passes_on_the_first_outcome_ignoring_case(reply) -> None:
    reply(calls=[("get_user_context", '{"query": "knowledge os"}')])
    await _run(_probe(any_of=[LOOKUP, ASK]))


async def test_fails_when_the_lookup_used_the_misheard_name(reply) -> None:
    reply(calls=[("get_user_context", '{"query": "knowledge or rest"}')])
    with pytest.raises(AssertionError, match="matched none of its outcomes"):
        await _run(_probe(any_of=[LOOKUP, ASK]))


async def test_fails_when_it_answers_without_lookup_or_ask(reply) -> None:
    reply(text="Recall lanes would map onto your notes and briefs.")
    with pytest.raises(AssertionError, match="outcome 2: Response did not contain"):
        await _run(_probe(any_of=[LOOKUP, ASK]))


def test_any_of_cannot_be_mixed_with_the_probes_own_assertions() -> None:
    with pytest.raises(ValueError, match="any_of replaces"):
        _probe(any_of=[LOOKUP, ASK], expected_tools=["recall"])


def test_any_of_needs_two_outcomes() -> None:
    with pytest.raises(ValueError, match="two or more"):
        _probe(any_of=[LOOKUP])


async def test_reports_which_outcome_matched(reply, capsys) -> None:
    reply(text="Did you mean Knowledge OS?")
    await _run(_probe(any_of=[LOOKUP, ASK]))
    assert "probe 'p' matched outcome 2 of 2" in capsys.readouterr().out
