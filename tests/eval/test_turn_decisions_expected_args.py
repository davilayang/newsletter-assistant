"""`expected_tool_arguments` — assert the VALUE a probe exists to guard.

DeepEval's argument metric is an LLM judge over "were these arguments
reasonable"; it is given no expected values (the runner builds
`DeepEvalToolCall(input_parameters={})`). A probe whose whole point is that an
item is fetched by `content_id` and never by URL therefore had no way to say so.
"""

import pytest

from eval.merge_gates.turn_decisions.helpers import ToolCall
from eval.merge_gates.turn_decisions.runner import assert_expected_tool_arguments


def _probe(**fields):
    """Build a valid Probe carrying only the fields under test."""
    from eval.merge_gates.turn_decisions.loader import Probe

    return Probe.model_validate(
        {"name": "p", "turns": [{"role": "user", "content": "hi"}], **fields}
    )


def test_passes_when_the_named_argument_matches():
    calls = [
        ToolCall(name="fetch_subscription_item", arguments='{"content_id": "kp::1"}')
    ]
    probe = _probe(
        expected_tool_arguments={"fetch_subscription_item": {"content_id": "kp::1"}}
    )
    assert_expected_tool_arguments(calls, probe)  # must not raise


def test_fails_when_the_item_was_fetched_by_url_instead():
    """The incident this guards: an item picked from a listing fetched by URL."""
    calls = [
        ToolCall(name="fetch_subscription_item", arguments='{"url": "https://x/y"}')
    ]
    probe = _probe(
        expected_tool_arguments={"fetch_subscription_item": {"content_id": "kp::1"}}
    )
    with pytest.raises(AssertionError, match="content_id"):
        assert_expected_tool_arguments(calls, probe)


def test_fails_when_the_argument_carries_the_wrong_value():
    calls = [
        ToolCall(name="fetch_subscription_item", arguments='{"content_id": "kp::2"}')
    ]
    probe = _probe(
        expected_tool_arguments={"fetch_subscription_item": {"content_id": "kp::1"}}
    )
    with pytest.raises(AssertionError, match="kp::2"):
        assert_expected_tool_arguments(calls, probe)


def test_noop_when_the_probe_declares_nothing():
    assert_expected_tool_arguments([], _probe())  # must not raise


def test_fails_when_an_earlier_call_to_the_same_tool_carried_the_wrong_value():
    """A retry does not launder a bad first call.

    `ask_about_content` loads a whole article's text by `content_id`; a wrong id
    makes it answer confidently from a different article. If only the last call
    were checked, that wrong load would be invisible to every assertion.
    """
    calls = [
        ToolCall(name="ask_about_content", arguments='{"content_id": "WRONG"}'),
        ToolCall(name="ask_about_content", arguments='{"content_id": "kp::1"}'),
    ]
    probe = _probe(
        expected_tool_arguments={"ask_about_content": {"content_id": "kp::1"}}
    )
    with pytest.raises(AssertionError, match="WRONG"):
        assert_expected_tool_arguments(calls, probe)
