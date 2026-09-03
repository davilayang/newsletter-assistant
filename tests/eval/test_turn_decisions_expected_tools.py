"""`expected_tools` — assert WHICH tool the model chose, by equality.

Replaces DeepEval's `ToolCorrectnessMetric`. That metric silently activated a
second, undeclared LLM whenever `available_tools` was passed, took the MINIMUM
of the deterministic score and that model's opinion, and fed that model only the
user messages — so on a multi-turn probe it could not see that content had
already been fetched, and vetoed correct calls. Every probe in the corpus
expects at most one tool, so none of the library's ordering / partial-credit
machinery was ever engaged.
"""

import pytest

from eval.merge_gates.turn_decisions.helpers import ToolCall
from eval.merge_gates.turn_decisions.runner import assert_expected_tools


def _probe(**fields):
    """Build a valid Probe carrying only the fields under test."""
    from eval.merge_gates.turn_decisions.loader import Probe

    return Probe.model_validate(
        {"name": "p", "turns": [{"role": "user", "content": "hi"}], **fields}
    )


def test_fails_when_the_expected_tool_was_never_called():
    calls = [ToolCall(name="recall", arguments="{}")]
    probe = _probe(expected_tools=["ask_about_content"])
    with pytest.raises(AssertionError, match="ask_about_content"):
        assert_expected_tools(calls, probe)


def test_exact_match_fails_when_an_extra_tool_was_also_called():
    calls = [
        ToolCall(name="ask_about_content", arguments="{}"),
        ToolCall(name="save_note", arguments="{}"),
    ]
    probe = _probe(expected_tools=["ask_about_content"], exact_match=True)
    with pytest.raises(AssertionError, match="save_note"):
        assert_expected_tools(calls, probe)


def test_without_exact_match_other_calls_are_allowed():
    calls = [
        ToolCall(name="ask_about_content", arguments="{}"),
        ToolCall(name="save_note", arguments="{}"),
    ]
    probe = _probe(expected_tools=["ask_about_content"])
    assert_expected_tools(calls, probe)  # must not raise


def test_exact_match_fails_when_the_expected_tool_was_called_twice():
    """A doubled write is not an exact match — DeepEval compared call LISTS."""
    calls = [
        ToolCall(name="save_note", arguments="{}"),
        ToolCall(name="save_note", arguments="{}"),
    ]
    probe = _probe(expected_tools=["save_note"], exact_match=True)
    with pytest.raises(AssertionError, match="save_note"):
        assert_expected_tools(calls, probe)
