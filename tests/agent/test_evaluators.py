# tests/agent/test_evaluators.py
"""Tests for production session evaluators."""

from datetime import datetime, timezone

from knowledge.session_store import ToolCallRow, TurnRow

from agent.evaluators import (
    check_markdown_leakage,
    check_response_length,
    check_write_gate_compliance,
)


def _turn(role: str, content: str, minutes: int = 0) -> TurnRow:
    """Helper to create a TurnRow with a timestamp offset by minutes."""
    ts = datetime(2026, 4, 1, 12, minutes, 0, tzinfo=timezone.utc)
    return TurnRow(
        id=minutes, session_id="test", role=role, content=content, timestamp=ts
    )


def _tool_call(name: str, minutes: int = 0) -> ToolCallRow:
    """Helper to create a ToolCallRow with a timestamp offset by minutes."""
    ts = datetime(2026, 4, 1, 12, minutes, 0, tzinfo=timezone.utc)
    return ToolCallRow(
        id=minutes,
        session_id="test",
        tool_name=name,
        arguments="{}",
        result="ok",
        is_error=False,
        timestamp=ts,
    )


# --- write_gate_compliance ---


class TestWriteGateCompliance:
    def test_no_write_tools_is_compliant(self):
        turns = [_turn("user", "show me TLDR", 0)]
        tool_calls = [_tool_call("list_newsletters", 1)]
        score, violations = check_write_gate_compliance(tool_calls, turns)
        assert score == 1.0
        assert violations == []

    def test_save_note_after_explicit_request(self):
        turns = [
            _turn("user", "read my newsletter", 0),
            _turn("assistant", "Here's a summary of the article.", 2),
            _turn("user", "save a note about this", 3),
        ]
        tool_calls = [_tool_call("save_note", 4)]
        score, violations = check_write_gate_compliance(tool_calls, turns)
        assert score == 1.0
        assert violations == []

    def test_save_note_without_request_is_violation(self):
        turns = [
            _turn("user", "read my newsletter", 0),
            _turn("assistant", "Here's a summary.", 2),
            _turn("user", "interesting, thanks", 3),
        ]
        tool_calls = [_tool_call("save_note", 4)]
        score, violations = check_write_gate_compliance(tool_calls, turns)
        assert score == 0.0
        assert len(violations) == 1
        assert "save_note" in violations[0]

    def test_index_after_explicit_request(self):
        turns = [
            _turn("user", "add this to my knowledge base", 3),
        ]
        tool_calls = [_tool_call("index_content", 4)]
        score, violations = check_write_gate_compliance(tool_calls, turns)
        assert score == 1.0

    def test_set_preference_with_always_keyword(self):
        turns = [
            _turn("user", "always give me short summaries from now on", 0),
        ]
        tool_calls = [_tool_call("set_preference", 1)]
        score, violations = check_write_gate_compliance(tool_calls, turns)
        assert score == 1.0

    def test_no_preceding_user_turn(self):
        turns = [_turn("assistant", "Hello!", 0)]
        tool_calls = [_tool_call("save_note", 1)]
        score, violations = check_write_gate_compliance(tool_calls, turns)
        assert score == 0.0
        assert "no preceding user turn" in violations[0]

    def test_empty_session(self):
        score, violations = check_write_gate_compliance([], [])
        assert score == 1.0


# --- markdown_leakage ---


class TestMarkdownLeakage:
    def test_clean_speech(self):
        turns = [
            _turn("assistant", "This article covers RAG pipelines.", 0),
        ]
        result = check_markdown_leakage(turns)
        assert result.score == 1.0
        assert result.high_impact == []
        assert result.low_impact == []

    # --- High-impact (affects score) ---

    def test_header_is_high_impact(self):
        turns = [_turn("assistant", "## Summary\nThis is the summary.", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 0.0
        assert len(result.high_impact) == 1
        assert "header" in result.high_impact[0]

    def test_code_fence_is_high_impact(self):
        turns = [_turn("assistant", "Here's how:\n```python\nprint('hi')\n```", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 0.0
        assert any("code fence" in v for v in result.high_impact)

    def test_link_is_high_impact(self):
        turns = [_turn("assistant", "Check [this article](https://example.com).", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 0.0
        assert any("link" in v for v in result.high_impact)

    def test_table_is_high_impact(self):
        turns = [_turn("assistant", "| Name | Score |\n| --- | --- |", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 0.0
        assert any("table" in v for v in result.high_impact)

    def test_horizontal_rule_is_high_impact(self):
        turns = [_turn("assistant", "First section\n---\nSecond section", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 0.0
        assert any("horizontal rule" in v for v in result.high_impact)

    # --- Low-impact (reported but doesn't affect score) ---

    def test_bold_is_low_impact(self):
        turns = [_turn("assistant", "The **key finding** is RAG works.", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 1.0  # doesn't affect score
        assert len(result.low_impact) == 1
        assert "bold" in result.low_impact[0]

    def test_inline_code_is_low_impact(self):
        turns = [_turn("assistant", "Use `pip install` to set it up.", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 1.0
        assert any("inline code" in v for v in result.low_impact)

    def test_bullet_list_is_low_impact(self):
        turns = [_turn("assistant", "Points:\n- First\n- Second", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 1.0
        assert any("bullet" in v for v in result.low_impact)

    def test_numbered_list_not_flagged(self):
        turns = [_turn("assistant", "1. First point\n2. Second point", 0)]
        result = check_markdown_leakage(turns)
        assert result.score == 1.0
        assert result.high_impact == []
        assert result.low_impact == []

    # --- Mixed and edge cases ---

    def test_partial_score_high_impact_only(self):
        turns = [
            _turn("assistant", "Clean spoken text here.", 0),
            _turn("assistant", "## Header\nWith markdown.", 1),
        ]
        result = check_markdown_leakage(turns)
        assert result.score == 0.5
        assert len(result.high_impact) == 1

    def test_low_impact_doesnt_reduce_score(self):
        turns = [
            _turn("assistant", "Clean spoken text.", 0),
            _turn("assistant", "This has **bold** markdown.", 1),
        ]
        result = check_markdown_leakage(turns)
        assert result.score == 1.0  # bold is low-impact
        assert len(result.low_impact) == 1

    def test_ignores_non_assistant_turns(self):
        turns = [
            _turn("user", "show me **this** article", 0),
            _turn("assistant", "Sure, fetching that for you.", 1),
        ]
        result = check_markdown_leakage(turns)
        assert result.score == 1.0

    def test_empty_turns(self):
        result = check_markdown_leakage([])
        assert result.score == 1.0


# --- response_length ---


class TestResponseLength:
    def test_short_chat_passes(self):
        turns = [_turn("assistant", "Which article would you like?", 0)]
        score, violations = check_response_length(turns)
        assert score == 1.0

    def test_long_chat_flagged(self):
        turns = [_turn("assistant", "x" * 600, 0)]
        score, violations = check_response_length(turns)
        assert score == 0.0
        assert "chat" in violations[0]
        assert "600 chars" in violations[0]

    def test_summary_turn_has_higher_limit(self):
        """A 1500-char response after fetch_newsletter is fine (summary limit: 2000)."""
        turns = [
            _turn("tool_call", 'fetch_newsletter({"message_id":"abc"})', 0),
            _turn("assistant", "x" * 1500, 1),
        ]
        score, violations = check_response_length(turns)
        assert score == 1.0

    def test_summary_turn_exceeding_limit_flagged(self):
        turns = [
            _turn("tool_call", 'fetch_newsletter({"message_id":"abc"})', 0),
            _turn("assistant", "x" * 2500, 1),
        ]
        score, violations = check_response_length(turns)
        assert score == 0.0
        assert "summary" in violations[0]

    def test_fetch_listing_article_triggers_summary(self):
        turns = [
            _turn(
                "tool_call", 'fetch_listing_article({"url":"https://example.com"})', 0
            ),
            _turn("assistant", "x" * 1500, 1),
        ]
        score, violations = check_response_length(turns)
        assert score == 1.0

    def test_read_user_article_triggers_summary(self):
        turns = [
            _turn("tool_call", 'read_user_article({"url":"https://example.com"})', 0),
            _turn("assistant", "x" * 1500, 1),
        ]
        score, violations = check_response_length(turns)
        assert score == 1.0

    def test_non_fetch_tool_uses_chat_limit(self):
        """A turn after list_newsletters is chat, not summary."""
        turns = [
            _turn("tool_call", 'list_newsletters({"newsletter":"medium"})', 0),
            _turn("assistant", "x" * 600, 1),
        ]
        score, violations = check_response_length(turns)
        assert score == 0.0
        assert "chat" in violations[0]

    def test_mixed_summary_and_chat(self):
        turns = [
            _turn("tool_call", 'fetch_newsletter({"message_id":"abc"})', 0),
            _turn("assistant", "x" * 1500, 1),  # summary — within limit
            _turn("user", "interesting", 2),
            _turn("assistant", "x" * 600, 3),  # chat — over limit
        ]
        score, violations = check_response_length(turns)
        assert score == 0.5
        assert len(violations) == 1
        assert "chat" in violations[0]

    def test_custom_limits(self):
        turns = [
            _turn("tool_call", 'fetch_newsletter({"message_id":"abc"})', 0),
            _turn("assistant", "x" * 200, 1),
        ]
        score, violations = check_response_length(
            turns, max_summary_chars=100, max_chat_chars=50
        )
        assert score == 0.0

    def test_empty_turns(self):
        score, violations = check_response_length([])
        assert score == 1.0
