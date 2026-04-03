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
            _turn(
                "assistant",
                "This article covers RAG pipelines and their applications.",
                0,
            ),
        ]
        score, violations = check_markdown_leakage(turns)
        assert score == 1.0
        assert violations == []

    def test_bold_detected(self):
        turns = [
            _turn("assistant", "The **key finding** is that RAG works well.", 0),
        ]
        score, violations = check_markdown_leakage(turns)
        assert score == 0.0
        assert len(violations) == 1

    def test_bullet_list_detected(self):
        turns = [
            _turn(
                "assistant", "Here are the points:\n- First point\n- Second point", 0
            ),
        ]
        score, violations = check_markdown_leakage(turns)
        assert score == 0.0

    def test_header_detected(self):
        turns = [
            _turn("assistant", "## Summary\nThis is the summary.", 0),
        ]
        score, violations = check_markdown_leakage(turns)
        assert score == 0.0

    def test_inline_code_detected(self):
        turns = [
            _turn("assistant", "You can use `pip install` to set it up.", 0),
        ]
        score, violations = check_markdown_leakage(turns)
        assert score == 0.0

    def test_partial_score(self):
        turns = [
            _turn("assistant", "Clean spoken text here.", 0),
            _turn("assistant", "This has **bold** markdown.", 1),
        ]
        score, violations = check_markdown_leakage(turns)
        assert score == 0.5
        assert len(violations) == 1

    def test_ignores_non_assistant_turns(self):
        turns = [
            _turn("user", "show me **this** article", 0),
            _turn("assistant", "Sure, fetching that for you.", 1),
        ]
        score, violations = check_markdown_leakage(turns)
        assert score == 1.0

    def test_empty_turns(self):
        score, violations = check_markdown_leakage([])
        assert score == 1.0


# --- response_length ---


class TestResponseLength:
    def test_short_response_passes(self):
        turns = [_turn("assistant", "This is a short summary.", 0)]
        score, violations = check_response_length(turns)
        assert score == 1.0

    def test_long_response_flagged(self):
        turns = [_turn("assistant", "x" * 600, 0)]
        score, violations = check_response_length(turns)
        assert score == 0.0
        assert "600 chars" in violations[0]

    def test_custom_max_chars(self):
        turns = [_turn("assistant", "x" * 200, 0)]
        score, violations = check_response_length(turns, max_chars=100)
        assert score == 0.0

    def test_partial_score(self):
        turns = [
            _turn("assistant", "Short.", 0),
            _turn("assistant", "x" * 600, 1),
            _turn("assistant", "Also short.", 2),
        ]
        score, violations = check_response_length(turns)
        assert abs(score - 2 / 3) < 0.01
        assert len(violations) == 1

    def test_empty_turns(self):
        score, violations = check_response_length([])
        assert score == 1.0
