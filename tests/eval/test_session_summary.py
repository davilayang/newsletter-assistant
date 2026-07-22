# tests/eval/test_session_summary.py
"""Tests for the session-summary compliance contract check."""

from eval.merge_gates.session_summary.session_summary_compliance import (
    check_session_summary_compliance,
)


class TestSessionSummaryCompliance:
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
