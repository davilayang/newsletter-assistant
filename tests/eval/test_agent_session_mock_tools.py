"""Unit tests for `eval.merge_gates.agent_session.mock_tools` dispatcher."""

import pytest

from eval.merge_gates.agent_session.mock_tools import (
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


def test_rules_from_yaml_picks_up_from_session_and_turn_ordinal():
    fixture = {
        "mock_tools": {
            "ask_about_content": [
                {
                    "match": {"content_id": "x"},
                    "from_session": "newsletter-abc",
                    "turn_ordinal": 3,
                }
            ]
        }
    }
    rules = rules_from_yaml(fixture)
    assert rules[0].from_session == "newsletter-abc"
    assert rules[0].turn_ordinal == 3


def test_dispatcher_resolves_from_session_via_callback():
    captured: dict = {}

    def fake_resolver(*, tool_name, session_id, turn_ordinal):
        captured["args"] = (tool_name, session_id, turn_ordinal)
        return "canned from recorded session"

    dispatcher = MockToolDispatcher(
        rules=[
            MockRule(
                tool_name="ask_about_content",
                match={"content_id": "x"},
                nth=1,
                result="",
                from_session="newsletter-abc",
                turn_ordinal=3,
            )
        ],
        recorded_result_resolver=fake_resolver,
    )
    out = dispatcher.dispatch("ask_about_content", {"content_id": "x"})
    assert out == "canned from recorded session"
    assert captured["args"] == ("ask_about_content", "newsletter-abc", 3)


def test_dispatcher_raises_when_from_session_present_but_no_resolver():
    dispatcher = MockToolDispatcher(
        rules=[
            MockRule(
                tool_name="ask_about_content",
                match={"content_id": "x"},
                nth=1,
                result="",
                from_session="newsletter-abc",
                turn_ordinal=3,
            )
        ]
    )
    with pytest.raises(RuntimeError) as exc:
        dispatcher.dispatch("ask_about_content", {"content_id": "x"})
    assert "resolver" in str(exc.value).lower()
