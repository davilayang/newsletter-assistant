"""Unit tests for the `forbidden_tools` probe key in llm_probe."""

import pytest

from eval.llm_probe.helpers import ToolCall
from eval.llm_probe.runner import _assert_no_forbidden_tools


def test_forbidden_tool_call_raises() -> None:
    calls = [ToolCall(name="fetch_user_content", arguments="{}")]
    with pytest.raises(AssertionError, match="fetch_user_content"):
        _assert_no_forbidden_tools(calls, ["fetch_user_content"])


def test_non_forbidden_calls_pass() -> None:
    calls = [ToolCall(name="ask_about_content", arguments="{}")]
    _assert_no_forbidden_tools(calls, ["fetch_user_content"])
    _assert_no_forbidden_tools([], ["fetch_user_content"])
