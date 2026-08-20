"""Unit tests for `eval.merge_gates.run_effects.assertions.resilience`."""

from eval.merge_gates.run_effects.assertions.content import CapturedToolCall
from eval.merge_gates.run_effects.assertions.resilience import (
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
