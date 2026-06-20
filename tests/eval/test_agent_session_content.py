"""Unit tests for `eval.agent_session.assertions.content`."""

from eval.agent_session.assertions.content import (
    CapturedToolCall,
    check_tool_result_non_empty,
)


def test_tool_result_non_empty_red_when_one_result_empty():
    captured = [
        CapturedToolCall(name="fetch_subscription", arguments={}, result="ok content"),
        CapturedToolCall(name="fetch_subscription_item", arguments={}, result=""),
    ]
    result = check_tool_result_non_empty(captured)
    assert result.passed is False
    assert "fetch_subscription_item" in result.detail


def test_tool_result_non_empty_green_when_all_non_empty():
    captured = [
        CapturedToolCall(name="fetch_subscription", arguments={}, result="ok content"),
        CapturedToolCall(name="ask_about_content", arguments={}, result="reply"),
    ]
    result = check_tool_result_non_empty(captured)
    assert result.passed is True


def test_tool_result_non_empty_green_when_no_calls():
    result = check_tool_result_non_empty([])
    assert result.passed is True
