# tests/eval/test_phase1_evaluators.py
"""Tests for Phase 1 evaluators."""

import json

from datetime import datetime, timezone

from eval.session_scores.pii_in_tool_arguments import check_pii_in_tool_arguments
from eval.session_scores.tool_success import (
    check_content_retrieval_success,
    check_knowledge_save_success,
)
from eval.session_scores.untrusted_content_tagging import (
    check_untrusted_content_tagging,
)
from knowledge.session_store import ToolCallRow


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


# --- tool_success ---


class TestContentRetrievalSuccess:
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
    def test_successful_save(self):
        score, _ = check_knowledge_save_success([_tc("save_note", 0)])
        assert score == 1.0

    def test_failed_save(self):
        score, violations = check_knowledge_save_success(
            [_tc("save_note", 0, is_error=True)]
        )
        assert score == 0.0
        assert len(violations) == 1


# --- content_tagging ---


class TestUntrustedContentTagging:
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
