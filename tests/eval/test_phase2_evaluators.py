# tests/eval/test_phase2_evaluators.py
"""Tests for Phase 2 evaluators."""

from datetime import datetime, timezone

from eval.post_session.context_pressure import check_context_pressure
from eval.post_session.session_summary_compliance import (
    check_session_summary_compliance,
)
from eval.post_session.speech_fluency import check_speech_fluency
from knowledge.session_store import TurnRow


def _turn(role: str, content: str, minutes: int = 0) -> TurnRow:
    ts = datetime(2026, 4, 1, 12, minutes, 0, tzinfo=timezone.utc)
    return TurnRow(
        id=minutes, session_id="test", role=role, content=content, timestamp=ts
    )


# --- speech_fluency ---


class TestSpeechFluency:
    def test_empty_returns_perfect(self):
        assert check_speech_fluency([]) == (1.0, [])

    def test_clean_speech(self):
        turns = [_turn("assistant", "Here is a summary of the article.", 0)]
        score, violations = check_speech_fluency(turns)
        assert score == 1.0
        assert violations == []

    def test_raw_url_penalized(self):
        turns = [
            _turn("assistant", "Check out https://example.com/very/long/path/here", 0)
        ]
        score, violations = check_speech_fluency(turns)
        assert score < 1.0
        assert any("raw_url" in v for v in violations)

    def test_bold_markdown_penalized(self):
        turns = [_turn("assistant", "The **key takeaway** is that models improve.", 0)]
        score, violations = check_speech_fluency(turns)
        assert score < 1.0
        assert any("bold" in v for v in violations)

    def test_code_fence_penalized(self):
        turns = [_turn("assistant", "Here is code:\n```python\nprint('hi')\n```", 0)]
        score, violations = check_speech_fluency(turns)
        assert score < 1.0
        assert any("code_fence" in v for v in violations)

    def test_header_penalized(self):
        turns = [_turn("assistant", "## Summary\nThe article discusses...", 0)]
        score, violations = check_speech_fluency(turns)
        assert score < 1.0
        assert any("header" in v for v in violations)

    def test_content_id_leak_penalized(self):
        turns = [
            _turn(
                "assistant",
                "I found [content_id: abc123] interesting",
                0,
            )
        ]
        score, violations = check_speech_fluency(turns)
        assert score < 1.0
        assert any("content_id_leak" in v for v in violations)

    def test_user_turns_ignored(self):
        turns = [_turn("user", "https://example.com/very/long/path/here/too", 0)]
        score, _ = check_speech_fluency(turns)
        assert score == 1.0


# --- session_summary_compliance ---


class TestSessionSummaryCompliance:
    def test_empty_summary_returns_perfect(self):
        assert check_session_summary_compliance(None, 10) == (1.0, [])
        assert check_session_summary_compliance("", 10) == (1.0, [])

    def test_compliant_summary(self):
        summary = (
            "Medium Daily Digest — RAG chunking strategies, LFM benchmarks, "
            "and agent harness design patterns for production systems. "
            "Three articles explored retrieval-augmented generation optimization "
            "techniques including sliding window and semantic chunking approaches. "
            "Questions focused on practical implementation details and performance "
            "tradeoffs between chunk size and retrieval precision. Interest in "
            "benchmarking methodology and reproducibility of published results. "
            "Discussion also covered deployment considerations for vector stores "
            "and the impact of embedding model choice on downstream accuracy. "
            "Follow-up planned on hybrid search combining dense and sparse retrieval."
        )
        score, violations = check_session_summary_compliance(summary, 20)
        assert score == 1.0
        assert violations == []

    def test_banned_opener(self):
        summary = (
            "The user explored articles about RAG chunking. " + "Filler text. " * 15
        )
        score, violations = check_session_summary_compliance(summary, 20)
        assert score < 1.0
        assert any("Banned opener" in v for v in violations)

    def test_temporal_reference(self):
        summary = (
            "Medium digest — RAG strategies discussed today. "
            + "More filler text for word count. " * 10
        )
        score, violations = check_session_summary_compliance(summary, 20)
        assert score < 1.0
        assert any("Temporal" in v for v in violations)

    def test_markdown_in_summary(self):
        summary = "**Medium digest** — RAG strategies explored. " + "Filler text. " * 15
        score, violations = check_session_summary_compliance(summary, 20)
        assert score < 1.0
        assert any("Markdown" in v for v in violations)

    def test_word_count_too_short(self):
        summary = "Short summary."
        score, violations = check_session_summary_compliance(summary, 20)
        assert score < 1.0
        assert any("Word count" in v for v in violations)

    def test_routine_action(self):
        summary = (
            "Medium digest — RAG strategies explored. The assistant saved a note "
            "about chunking approaches. " + "More context here. " * 10
        )
        score, violations = check_session_summary_compliance(summary, 20)
        assert score < 1.0
        assert any("Routine" in v for v in violations)

    def test_trivial_session_allows_short(self):
        summary = "Brief greeting, no substantive content discussed."
        score, violations = check_session_summary_compliance(summary, 3)
        # Trivial: <6 turns, max 2 sentences allowed
        assert score >= 0.8  # word count check passes for trivial


# --- context_pressure ---


class TestContextPressure:
    def test_empty_returns_perfect(self):
        assert check_context_pressure([]) == (1.0, [])

    def test_too_few_turns(self):
        turns = [_turn("assistant", "Hello!", i) for i in range(3)]
        score, _ = check_context_pressure(turns)
        assert score == 1.0

    def test_no_growth(self):
        turns = [_turn("assistant", "x" * 200, i) for i in range(6)]
        score, _ = check_context_pressure(turns)
        assert score == 1.0

    def test_growth_detected(self):
        # First half: 100 chars, second half: 300 chars (200% growth)
        turns = [
            _turn("assistant", "x" * 100, 0),
            _turn("assistant", "x" * 100, 1),
            _turn("assistant", "x" * 300, 2),
            _turn("assistant", "x" * 300, 3),
        ]
        score, violations = check_context_pressure(turns)
        assert score == 0.0  # 200% growth → max(0, 1-2.0) = 0.0
        assert len(violations) == 1

    def test_mild_growth(self):
        # First half: 200 chars, second half: 240 chars (20% growth)
        turns = [
            _turn("assistant", "x" * 200, 0),
            _turn("assistant", "x" * 200, 1),
            _turn("assistant", "x" * 240, 2),
            _turn("assistant", "x" * 240, 3),
        ]
        score, _ = check_context_pressure(turns)
        assert 0.7 < score < 1.0  # 20% growth → 0.8

    def test_short_content_filtered(self):
        # Content <=20 chars is filtered out
        turns = [
            _turn("assistant", "ok", 0),
            _turn("assistant", "sure", 1),
            _turn("assistant", "yes", 2),
            _turn("assistant", "got it", 3),
        ]
        score, _ = check_context_pressure(turns)
        assert score == 1.0  # all filtered, <4 remaining
