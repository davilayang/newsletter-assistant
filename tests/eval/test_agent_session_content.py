"""Unit tests for `eval.merge_gates.agent_session.assertions.content`."""

from eval.merge_gates.agent_session.assertions.content import (
    CapturedToolCall,
    check_response_must_not_contain,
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


def test_response_must_not_contain_red_when_any_phrase_present():
    from eval.merge_gates.agent_session.assertions.content import (
        check_response_must_not_contain,
    )

    contents = [
        "Here is the summary.",
        "Hope that helps. What stuck or what would you push back on?",
    ]
    result = check_response_must_not_contain(contents, ["what stuck"])
    assert result.passed is False
    assert "what stuck" in result.detail.lower()


def test_response_must_not_contain_red_case_insensitive():
    from eval.merge_gates.agent_session.assertions.content import (
        check_response_must_not_contain,
    )

    contents = ["You've been exploring X"]
    result = check_response_must_not_contain(contents, ["You've been exploring"])
    assert result.passed is False


def test_response_must_not_contain_green_when_no_match():
    from eval.merge_gates.agent_session.assertions.content import (
        check_response_must_not_contain,
    )

    contents = ["Here is the article summary in three points."]
    result = check_response_must_not_contain(contents, ["what stuck", "you've been"])
    assert result.passed is True


def test_response_must_not_contain_green_when_no_forbidden_list():
    from eval.merge_gates.agent_session.assertions.content import (
        check_response_must_not_contain,
    )

    result = check_response_must_not_contain(["anything"], [])
    assert result.passed is True


def test_forbidden_phrase_matches_across_typographic_apostrophe():
    """Models emit U+2019 (') where fixtures use ASCII ('); a byte-exact
    match would let a forbidden phrase slip through on punctuation alone."""
    result = check_response_must_not_contain(
        ["The author’s point is clear"], ["author's"]
    )
    assert result.passed is False
