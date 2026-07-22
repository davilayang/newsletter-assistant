# tests/eval/test_phase2_evaluators.py
"""Tests for Phase 2 evaluators."""

from datetime import datetime, timezone

from eval.session_scores.context_pressure import check_context_pressure
from knowledge.session_store import TurnRow


def _turn(role: str, content: str, minutes: int = 0) -> TurnRow:
    ts = datetime(2026, 4, 1, 12, minutes, 0, tzinfo=timezone.utc)
    return TurnRow(
        id=minutes, session_id="test", role=role, content=content, timestamp=ts
    )


# --- context_pressure ---


class TestContextPressure:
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
