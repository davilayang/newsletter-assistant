# tests/eval/test_content_value.py
"""Tests for content value chain evaluator."""

from datetime import datetime, timezone

from eval.post_session.content_value_chain import check_content_value_chain
from knowledge.session_store import ToolCallRow


def _tc(
    name: str, minutes: int = 0, result: str = "ok", args: str = "{}"
) -> ToolCallRow:
    ts = datetime(2026, 4, 1, 12, minutes, 0, tzinfo=timezone.utc)
    return ToolCallRow(
        id=minutes,
        session_id="test",
        tool_name=name,
        arguments=args,
        result=result,
        is_error=False,
        timestamp=ts,
    )


def _tc_err(name: str, minutes: int = 0) -> ToolCallRow:
    ts = datetime(2026, 4, 1, 12, minutes, 0, tzinfo=timezone.utc)
    return ToolCallRow(
        id=minutes,
        session_id="test",
        tool_name=name,
        arguments="{}",
        result="error",
        is_error=True,
        timestamp=ts,
    )


class TestContentValueChain:
    def test_no_fetches_returns_perfect(self):
        tool_calls = [_tc("fetch_subscription", 0)]
        score, details = check_content_value_chain(tool_calls)
        assert score == 1.0
        assert details == []

    def test_full_engagement_chain(self):
        """fetch → ask → save = 1.0"""
        tool_calls = [
            _tc(
                "fetch_user_content",
                0,
                result="[content_id: web::http://example.com] article text",
            ),
            _tc("ask_about_content", 1),
            _tc("save_note", 2),
        ]
        score, details = check_content_value_chain(tool_calls)
        assert score == 1.0
        assert any("fetch→ask→save" in d for d in details)

    def test_fetch_and_save_only(self):
        """fetch → save = 0.75"""
        tool_calls = [
            _tc("fetch_subscription_item", 0, result="[content_id: medium::123] text"),
            _tc("save_note", 1),
        ]
        score, details = check_content_value_chain(tool_calls)
        assert score == 0.75

    def test_fetch_and_ask_only(self):
        """fetch → ask = 0.50"""
        tool_calls = [
            _tc(
                "fetch_user_content",
                0,
                result="[content_id: web::http://example.com] text",
            ),
            _tc("ask_about_content", 1),
        ]
        score, details = check_content_value_chain(tool_calls)
        assert score == 0.50

    def test_fetch_nothing(self):
        """fetch → nothing = 0.0"""
        tool_calls = [
            _tc(
                "fetch_user_content",
                0,
                result="[content_id: web::http://example.com] text",
            ),
        ]
        score, details = check_content_value_chain(tool_calls)
        assert score == 0.0
        assert any("fetch→nothing" in d for d in details)

    def test_mixed_articles(self):
        """Two articles: one full engagement, one skimmed → average 0.5"""
        tool_calls = [
            _tc(
                "fetch_subscription_item",
                0,
                result="[content_id: medium::article1] text",
            ),
            _tc("ask_about_content", 1),
            _tc("save_note", 2),
            _tc(
                "fetch_subscription_item",
                3,
                result="[content_id: medium::article2] text",
            ),
        ]
        score, details = check_content_value_chain(tool_calls)
        assert score == 0.5  # (1.0 + 0.0) / 2

    def test_index_content_counts_as_save(self):
        """index_content has same weight as save_note"""
        tool_calls = [
            _tc(
                "fetch_user_content",
                0,
                result="[content_id: web::http://example.com] text",
            ),
            _tc("index_content", 1),
        ]
        score, details = check_content_value_chain(tool_calls)
        assert score == 0.75

    def test_failed_fetch_ignored(self):
        """Error fetches don't count as articles"""
        tool_calls = [
            _tc_err("fetch_user_content", 0),
            _tc("save_note", 1),
        ]
        score, details = check_content_value_chain(tool_calls)
        assert score == 1.0  # no articles tracked
        assert details == []

    def test_content_id_from_url_fallback(self):
        """Falls back to URL from arguments when result has no content_id tag"""
        tool_calls = [
            _tc(
                "fetch_user_content",
                0,
                result="some text",
                args='{"url": "http://example.com/article"}',
            ),
            _tc("ask_about_content", 1),
        ]
        score, details = check_content_value_chain(tool_calls)
        assert score == 0.50
        assert any("example.com" in d for d in details)

    def test_empty_tool_calls(self):
        score, details = check_content_value_chain([])
        assert score == 1.0
        assert details == []
