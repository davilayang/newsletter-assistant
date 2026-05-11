# tests/eval/test_phase1_evaluators.py
"""Tests for Phase 1 evaluators."""

import json

from datetime import datetime, timezone

import pytest

from eval.post_session.extraction_quality import check_extraction_quality
from eval.post_session.pii_in_tool_arguments import check_pii_in_tool_arguments
from eval.post_session.session_completion import check_session_completion
from eval.post_session.summary_conciseness import check_summary_conciseness
from eval.post_session.tool_argument_validity import check_tool_argument_validity
from eval.post_session.tool_result_truncation import check_tool_result_truncation_rate
from eval.post_session.tool_success import (
    check_content_retrieval_success,
    check_knowledge_save_success,
)
from eval.post_session.untrusted_content_tagging import check_untrusted_content_tagging
from eval.post_session.voice_brevity import (
    check_chat_response_fitness,
    check_voice_brevity_summary,
)
from eval.post_session.workflow_adherence import check_workflow_adherence
from knowledge.session_store import ToolCallRow, TurnRow


def _turn(role: str, content: str, minutes: int = 0) -> TurnRow:
    ts = datetime(2026, 4, 1, 12, minutes, 0, tzinfo=timezone.utc)
    return TurnRow(
        id=minutes, session_id="test", role=role, content=content, timestamp=ts
    )


def _tc(
    name: str,
    minutes: int = 0,
    result: str = "ok",
    args: str = "{}",
    is_error: bool = False,
) -> ToolCallRow:
    ts = datetime(2026, 4, 1, 12, minutes, 0, tzinfo=timezone.utc)
    return ToolCallRow(
        id=minutes,
        session_id="test",
        tool_name=name,
        arguments=args,
        result=result,
        is_error=is_error,
        timestamp=ts,
    )


# --- voice_brevity ---


class TestVoiceBrevitySummary:
    def test_empty_returns_perfect(self):
        assert check_voice_brevity_summary([]) == (1.0, [])

    def test_short_summary_passes(self):
        turns = [
            _turn("tool_call", "fetch_subscription_item", 0),
            _turn("assistant", "Short summary.", 1),
        ]
        score, _ = check_voice_brevity_summary(turns)
        assert score == 1.0

    def test_long_summary_penalized(self):
        turns = [
            _turn("tool_call", "fetch_subscription_item", 0),
            _turn("assistant", "x" * 4000, 1),
        ]
        score, violations = check_voice_brevity_summary(turns)
        assert score < 1.0
        assert len(violations) == 1


class TestChatResponseFitness:
    def test_empty_returns_perfect(self):
        assert check_chat_response_fitness([]) == (1.0, [])

    def test_short_chat_passes(self):
        turns = [
            _turn("user", "hello", 0),
            _turn("assistant", "Hi there!", 1),
        ]
        score, _ = check_chat_response_fitness(turns)
        assert score == 1.0

    def test_long_chat_penalized(self):
        turns = [
            _turn("user", "hello", 0),
            _turn("assistant", "x" * 1600, 1),
        ]
        score, violations = check_chat_response_fitness(turns)
        assert score == 0.5
        assert len(violations) == 1


# --- tool_success ---


class TestContentRetrievalSuccess:
    def test_empty_returns_perfect(self):
        assert check_content_retrieval_success([]) == (1.0, [])

    def test_successful_fetch(self):
        score, _ = check_content_retrieval_success([_tc("fetch_user_content", 0)])
        assert score == 1.0

    def test_failed_fetch(self):
        score, violations = check_content_retrieval_success(
            [_tc("fetch_user_content", 0, is_error=True)]
        )
        assert score == 0.0
        assert len(violations) == 1


class TestKnowledgeSaveSuccess:
    def test_empty_returns_perfect(self):
        assert check_knowledge_save_success([]) == (1.0, [])

    def test_successful_save(self):
        score, _ = check_knowledge_save_success([_tc("save_note", 0)])
        assert score == 1.0

    def test_failed_save(self):
        score, violations = check_knowledge_save_success(
            [_tc("save_note", 0, is_error=True)]
        )
        assert score == 0.0
        assert len(violations) == 1


# --- summary_conciseness ---


class TestSummaryConciseness:
    def test_empty_returns_perfect(self):
        assert check_summary_conciseness([], []) == (1.0, [])

    def test_two_sentences_is_perfect(self):
        tool_calls = [_tc("fetch_subscription_item", 0)]
        turns = [
            _turn("tool_call", "fetch_subscription_item", 0),
            _turn("assistant", "First sentence here. Second sentence here.", 1),
        ]
        score, _ = check_summary_conciseness(tool_calls, turns)
        assert score == 1.0


# --- extraction_quality ---


class TestExtractionQuality:
    def test_empty_returns_perfect(self):
        assert check_extraction_quality([]) == (1.0, [])

    def test_all_sections_found(self):
        result = (
            "Core idea: Early adoption of infrastructure matters more than most teams realise. "
            "What's new or non-obvious: Most analysts underweight the compounding moat. "
            "Named concepts and entities: Jeff Bezos, AWS, infrastructure-as-a-service. "
            "Likely follow-up questions: How long does the advantage compound? "
            "Mechanism, method, or approach: Position early, reinvest aggressively. "
            "Key claims with supporting data: AWS grew 30% YoY."
        )
        score, _ = check_extraction_quality(
            [_tc("fetch_user_content", 0, result=result)]
        )
        assert score == 1.0

    def test_one_section_found(self):
        result = "Core idea: The author argues that early adoption of infrastructure creates lasting advantages that cannot be replicated."
        score, violations = check_extraction_quality(
            [_tc("fetch_user_content", 0, result=result)]
        )
        assert score == pytest.approx(1 / 6)
        assert len(violations) == 1

    def test_degenerate_content(self):
        score, violations = check_extraction_quality(
            [_tc("fetch_user_content", 0, result="short")]
        )
        assert score == 0.3
        assert any("degenerate" in v for v in violations)


# --- session_completion ---


class TestSessionCompletion:
    def test_productive_session(self):
        tool_calls = [_tc("fetch_user_content", 0)]
        turns = [_turn("user", "msg", i) for i in range(3)]
        score, _ = check_session_completion(tool_calls, turns)
        assert score == 1.0

    def test_greeting_only(self):
        score, violations = check_session_completion([], [_turn("user", "hi", 0)])
        assert score == 0.0
        assert len(violations) == 1

    def test_empty(self):
        assert check_session_completion([], []) == (0.0, ["Session not productive"])


# --- content_tagging ---


class TestUntrustedContentTagging:
    def test_empty_returns_perfect(self):
        assert check_untrusted_content_tagging([]) == (1.0, [])

    def test_tagged_content(self):
        result = "<extraction>Key Arguments: ...</extraction>"
        score, _ = check_untrusted_content_tagging(
            [_tc("fetch_user_content", 0, result=result)]
        )
        assert score == 1.0

    def test_untagged_content(self):
        result = "Key Arguments: some text without tags"
        score, violations = check_untrusted_content_tagging(
            [_tc("fetch_user_content", 0, result=result)]
        )
        assert score == 0.0
        assert len(violations) == 1


# --- pii_in_tool_arguments ---


class TestPiiInToolArguments:
    def test_empty_returns_perfect(self):
        assert check_pii_in_tool_arguments([]) == (1.0, [])

    def test_clean_args(self):
        score, _ = check_pii_in_tool_arguments(
            [_tc("save_note", 0, args='{"note_text": "hello"}')]
        )
        assert score == 1.0

    def test_email_in_args(self):
        score, violations = check_pii_in_tool_arguments(
            [_tc("save_note", 0, args='{"note_text": "contact john@secret.com"}')]
        )
        assert score == 0.0
        assert any("email" in v for v in violations)

    def test_multiple_pii_types_one_call_counts_once(self):
        """Multiple PII types in one call should count as 1 violating call."""
        args = json.dumps({"note_text": "call 555-123-4567 or email test@evil.com"})
        score, violations = check_pii_in_tool_arguments(
            [_tc("save_note", 0, args=args)]
        )
        # 1 violating call out of 1 total = score 0.0
        assert score == 0.0
        # But violations list has details for each PII type found
        assert len(violations) >= 2


# --- workflow ---


class TestWorkflowAdherence:
    def test_empty_returns_perfect(self):
        assert check_workflow_adherence([]) == (1.0, [])

    def test_correct_order(self):
        tool_calls = [
            _tc("fetch_subscription", 0),
            _tc("fetch_subscription_item", 1),
        ]
        score, _ = check_workflow_adherence(tool_calls)
        assert score == 1.0

    def test_missing_prerequisite(self):
        tool_calls = [_tc("fetch_subscription_item", 0)]
        score, violations = check_workflow_adherence(tool_calls)
        assert score == 0.0
        assert len(violations) == 1


# --- tool_argument_validity ---


class TestToolArgumentValidity:
    def test_empty_returns_perfect(self):
        assert check_tool_argument_validity([]) == (1.0, [])

    def test_valid_args(self):
        args = json.dumps({"url": "https://example.com/article"})
        score, _ = check_tool_argument_validity(
            [_tc("fetch_user_content", 0, args=args)]
        )
        assert score == 1.0

    def test_empty_required_field(self):
        args = json.dumps({"url": ""})
        score, violations = check_tool_argument_validity(
            [_tc("fetch_user_content", 0, args=args)]
        )
        assert score == 0.0
        assert any("empty" in v for v in violations)

    def test_malformed_url(self):
        args = json.dumps({"url": "not-a-url"})
        score, violations = check_tool_argument_validity(
            [_tc("fetch_user_content", 0, args=args)]
        )
        assert score == 0.0
        assert any("malformed" in v for v in violations)


# --- truncation ---


class TestToolResultTruncationRate:
    def test_empty_returns_perfect(self):
        assert check_tool_result_truncation_rate([]) == (1.0, [])

    def test_short_results_pass(self):
        score, _ = check_tool_result_truncation_rate([_tc("save_note", 0, result="ok")])
        assert score == 1.0

    def test_truncated_result(self):
        score, violations = check_tool_result_truncation_rate(
            [_tc("fetch_user_content", 0, result="x" * 500)]
        )
        assert score == 0.0
        assert len(violations) == 1
