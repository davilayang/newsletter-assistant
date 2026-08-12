# tests/eval/test_turn_decisions_text_assertions.py
# The substring assertions behind the `response_must_contain_any` /
# `response_must_not_contain` YAML keys in turn_decisions fixtures.

import pytest

from eval.merge_gates.turn_decisions.runner import (
    _assert_must_contain_any,
    _assert_must_not_contain,
)


class TestTypographicApostrophes:
    """Models emit U+2019 (') where fixtures are written with ASCII (').
    A byte-exact match makes every apostrophe-bearing phrase unmatchable,
    which silently fails probes whose response was in fact correct — e.g.
    `listing_boundary_signal_honesty` rejected "That's all that's currently
    in the KP queue" against the accepted phrase "that's all".
    """

    def test_curly_apostrophe_in_response_matches_ascii_phrase(self):
        _assert_must_contain_any("That’s all that’s in the queue", ["that's all"])

    def test_ascii_apostrophe_in_response_matches_curly_phrase(self):
        _assert_must_contain_any("That's all there is", ["that’s all"])

    def test_curly_apostrophe_still_trips_forbidden_phrase(self):
        with pytest.raises(AssertionError):
            _assert_must_not_contain("The author’s point is clear", ["author's"])


class TestPlainMatching:
    def test_missing_phrase_fails(self):
        with pytest.raises(AssertionError):
            _assert_must_contain_any("nothing relevant here", ["that's all"])

    def test_present_phrase_passes_case_insensitively(self):
        _assert_must_contain_any("THAT IS ALL", ["that is all"])

    def test_forbidden_phrase_absent_passes(self):
        _assert_must_not_contain("a clean response", ["the article"])
