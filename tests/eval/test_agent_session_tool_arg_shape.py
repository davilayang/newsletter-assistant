"""Unit tests for `eval.merge_gates.agent_session.assertions.tool_arg_shape`."""

from eval.merge_gates.agent_session.assertions.content import CapturedToolCall
from eval.merge_gates.agent_session.assertions.tool_arg_shape import (
    check_forbid_string_booleans,
)


def test_forbid_string_booleans_red_when_arg_is_string_true():
    captured = [
        CapturedToolCall(
            name="fetch_listing_article",
            arguments={"bypass_truncation": "true", "url": "https://x"},
            result="ok",
        ),
    ]
    spec = {"fetch_listing_article": {"forbid_string_booleans": ["bypass_truncation"]}}
    result = check_forbid_string_booleans(captured, spec)
    assert result.passed is False
    assert "bypass_truncation" in result.detail


def test_forbid_string_booleans_red_when_arg_is_string_false():
    captured = [
        CapturedToolCall(
            name="fetch_listing_article",
            arguments={"bypass_truncation": "False"},
            result="ok",
        ),
    ]
    spec = {"fetch_listing_article": {"forbid_string_booleans": ["bypass_truncation"]}}
    result = check_forbid_string_booleans(captured, spec)
    assert result.passed is False


def test_forbid_string_booleans_green_when_arg_is_real_bool():
    captured = [
        CapturedToolCall(
            name="fetch_listing_article",
            arguments={"bypass_truncation": True},
            result="ok",
        ),
    ]
    spec = {"fetch_listing_article": {"forbid_string_booleans": ["bypass_truncation"]}}
    result = check_forbid_string_booleans(captured, spec)
    assert result.passed is True


def test_forbid_string_booleans_ignores_other_tools():
    captured = [
        CapturedToolCall(
            name="ask_about_content",
            arguments={"bypass_truncation": "true"},
            result="ok",
        ),
    ]
    spec = {"fetch_listing_article": {"forbid_string_booleans": ["bypass_truncation"]}}
    result = check_forbid_string_booleans(captured, spec)
    assert result.passed is True


def test_forbid_string_booleans_green_when_no_spec():
    result = check_forbid_string_booleans([], {})
    assert result.passed is True
