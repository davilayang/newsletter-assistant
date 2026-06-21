"""Unit tests for `eval.agent_session.mock_tools` dispatcher."""

import pytest

from eval.agent_session.mock_tools import (
    AmbiguousMockMatch,
    MockRule,
    MockToolDispatcher,
    NoMockMatch,
    rules_from_yaml,
)


def test_subset_match_returns_canned_result():
    dispatcher = MockToolDispatcher(
        [
            MockRule(
                tool_name="fetch_subscription",
                match={"source": "kp_queue"},
                nth=1,
                result="canned listing",
            )
        ]
    )
    out = dispatcher.dispatch(
        "fetch_subscription", {"source": "kp_queue", "topic": "x"}
    )
    assert out == "canned listing"


def test_strict_field_mismatch_raises_no_match():
    dispatcher = MockToolDispatcher(
        [
            MockRule(
                tool_name="fetch_subscription",
                match={"source": "kp_queue"},
                nth=1,
                result="canned",
            )
        ]
    )
    with pytest.raises(NoMockMatch):
        dispatcher.dispatch("fetch_subscription", {"source": "other"})


def test_wrong_tool_name_raises_no_match():
    dispatcher = MockToolDispatcher(
        [MockRule(tool_name="fetch_subscription", match={}, nth=1, result="x")]
    )
    with pytest.raises(NoMockMatch):
        dispatcher.dispatch("ask_about_content", {})


def test_nth_ordinal_returns_each_rule_in_call_order():
    dispatcher = MockToolDispatcher(
        [
            MockRule(
                tool_name="fetch_subscription_item",
                match={"source": "kp_queue"},
                nth=1,
                result="first",
            ),
            MockRule(
                tool_name="fetch_subscription_item",
                match={"source": "kp_queue"},
                nth=2,
                result="second",
            ),
        ]
    )
    assert (
        dispatcher.dispatch("fetch_subscription_item", {"source": "kp_queue"})
        == "first"
    )
    assert (
        dispatcher.dispatch("fetch_subscription_item", {"source": "kp_queue"})
        == "second"
    )


def test_ambiguous_match_raises():
    dispatcher = MockToolDispatcher(
        [
            MockRule(tool_name="fetch_subscription", match={}, nth=1, result="a"),
            MockRule(
                tool_name="fetch_subscription",
                match={"source": "kp_queue"},
                nth=1,
                result="b",
            ),
        ]
    )
    with pytest.raises(AmbiguousMockMatch):
        dispatcher.dispatch("fetch_subscription", {"source": "kp_queue"})


def test_rules_from_yaml_parses_mock_tools_block():
    fixture = {
        "mock_tools": {
            "fetch_subscription": [
                {
                    "match": {"source": "kp_queue"},
                    "result": "listing content",
                }
            ],
            "fetch_subscription_item": [
                {
                    "match": {"source": "kp_queue"},
                    "nth": 1,
                    "result": "item content",
                }
            ],
        }
    }
    rules = rules_from_yaml(fixture)
    assert len(rules) == 2
    assert rules[0].tool_name == "fetch_subscription"
    assert rules[0].nth == 1
    assert rules[1].tool_name == "fetch_subscription_item"


def test_rules_from_yaml_returns_empty_when_no_mock_tools():
    assert rules_from_yaml({}) == []
