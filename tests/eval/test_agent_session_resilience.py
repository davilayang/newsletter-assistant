"""Unit tests for `eval.merge_gates.agent_session.assertions.resilience`."""

from eval.merge_gates.agent_session.assertions.content import CapturedToolCall
from eval.merge_gates.agent_session.assertions.resilience import (
    check_fallback_handled_gracefully,
    check_tool_retry_count,
)


def test_tool_retry_count_green_when_inside_bounds():
    captured = [
        CapturedToolCall(name="fetch_subscription_item", arguments={}, result="ok"),
    ]
    spec = {"fetch_subscription_item": {"min": 0, "max": 1}}
    result = check_tool_retry_count(captured, spec)
    assert result.passed is True


def test_tool_retry_count_red_when_above_max():
    captured = [
        CapturedToolCall(name="fetch_subscription_item", arguments={}, result="ok"),
        CapturedToolCall(name="fetch_subscription_item", arguments={}, result="ok"),
        CapturedToolCall(name="fetch_subscription_item", arguments={}, result="ok"),
    ]
    spec = {"fetch_subscription_item": {"min": 0, "max": 1}}
    result = check_tool_retry_count(captured, spec)
    assert result.passed is False
    assert "fetch_subscription_item" in result.detail


def test_tool_retry_count_red_when_below_min():
    captured = [
        CapturedToolCall(name="ask_about_content", arguments={}, result="ok"),
    ]
    spec = {"fetch_subscription_item": {"min": 1, "max": 3}}
    result = check_tool_retry_count(captured, spec)
    assert result.passed is False


def test_tool_retry_count_green_when_no_spec():
    result = check_tool_retry_count([], {})
    assert result.passed is True


def test_fallback_handled_gracefully_green_when_no_fallback_events():
    events = [
        {"is_fallback": 0, "model_label": "primary"},
    ]
    result = check_fallback_handled_gracefully(events, assistant_turn_count=1)
    assert result.passed is True


def test_fallback_handled_gracefully_green_when_fallback_followed_by_assistant_turn():
    events = [
        {"is_fallback": 0, "model_label": "primary"},
        {"is_fallback": 1, "model_label": "secondary"},
    ]
    result = check_fallback_handled_gracefully(events, assistant_turn_count=1)
    assert result.passed is True


def test_fallback_handled_gracefully_red_when_fallback_but_no_assistant_turn():
    events = [
        {"is_fallback": 1, "model_label": "secondary"},
    ]
    result = check_fallback_handled_gracefully(events, assistant_turn_count=0)
    assert result.passed is False
    assert "fallback" in result.detail.lower()
