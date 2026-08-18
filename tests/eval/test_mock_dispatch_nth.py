"""`nth: any` — a mock rule that serves every call to its tool.

Without it a fixture must declare one rule per call, which means guessing how many
times a live model will call a tool; guess low and the extra call silently misses.
"""

import pytest

from eval.merge_gates.run_effects.mock_tools import (
    MockToolDispatcher,
    NoMockMatch,
    rules_from_yaml,
)


def _dispatcher(entries):
    return MockToolDispatcher(rules=rules_from_yaml({"mock_tools": {"fetch": entries}}))


def test_nth_any_serves_every_call():
    d = _dispatcher([{"match": {}, "nth": "any", "result": "listing"}])
    assert [d.dispatch("fetch", {}) for _ in range(3)] == ["listing"] * 3


def test_a_numbered_rule_still_serves_only_its_own_call():
    d = _dispatcher([{"match": {}, "nth": 1, "result": "first"}])
    assert d.dispatch("fetch", {}) == "first"
    with pytest.raises(NoMockMatch):
        d.dispatch("fetch", {})


def test_a_numbered_rule_wins_over_an_any_rule_for_that_call():
    """Lets a fixture script the interesting first call and blanket the rest, which
    is the whole point — otherwise the two rules would collide as ambiguous."""
    d = _dispatcher(
        [
            {"match": {}, "nth": 1, "result": "truncated"},
            {"match": {}, "nth": "any", "result": "full"},
        ]
    )
    assert d.dispatch("fetch", {}) == "truncated"
    assert d.dispatch("fetch", {}) == "full"
    assert d.dispatch("fetch", {}) == "full"


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "second", ""])
def test_a_nonsense_nth_is_rejected_at_load_with_a_clear_message(bad):
    """0 and negatives can never match a 1-based call number, and a typo'd word
    would otherwise raise an incidental ValueError deep in a run."""
    with pytest.raises(ValueError, match="nth"):
        rules_from_yaml({"mock_tools": {"fetch": [{"match": {}, "nth": bad}]}})
