# tests/core/test_extraction_schemas.py
"""Unit tests for the three-call extraction pydantic schemas.

Covers the local roundtrip + validator surface. Cross-repo drift detection
against the pinned JSON fixture lives in `test_extraction_schema_drift.py`.
"""

import pytest

from core.extraction.schemas import ExtractionPayload, Followups, TopicCard
from pydantic import ValidationError

# ---------------------------------------------------------------------------
# TopicCard
# ---------------------------------------------------------------------------


def _valid_topic_card_kwargs() -> dict:
    return {
        "extracted_title": "Three-call extraction",
        "core_mechanism": "Three focused LLM calls share a cached prefix.",
        "best_example": "OpenAI prefix-cache gives 75% input discount within 5 minutes.",
        "transferable_pattern": "Split monolithic outputs when consumers diverge.",
        "main_tension": "Output tokens grow ~5% from per-call JSON wrapping.",
    }


def test_topic_card_minimal_required_fields_construct():
    card = TopicCard(**_valid_topic_card_kwargs())
    assert card.second_example is None
    assert card.candidate_tie_backs == []


def test_topic_card_with_optional_fields():
    kwargs = _valid_topic_card_kwargs() | {
        "second_example": "Anthropic cache_control breakpoints.",
        "candidate_tie_backs": ["OpenAI docs", "Anthropic contract"],
    }
    card = TopicCard(**kwargs)
    assert card.second_example == "Anthropic cache_control breakpoints."
    assert card.candidate_tie_backs == ["OpenAI docs", "Anthropic contract"]


def test_topic_card_missing_required_field_rejected():
    kwargs = _valid_topic_card_kwargs()
    del kwargs["core_mechanism"]
    with pytest.raises(ValidationError):
        TopicCard(**kwargs)


def test_topic_card_roundtrip_preserves_all_fields():
    kwargs = _valid_topic_card_kwargs() | {
        "second_example": "Second example here.",
        "candidate_tie_backs": ["a", "b", "c"],
    }
    original = TopicCard(**kwargs)
    raw = original.model_dump_json()
    restored = TopicCard.model_validate_json(raw)
    assert restored == original


# ---------------------------------------------------------------------------
# Followups
# ---------------------------------------------------------------------------


def test_followups_accepts_four_questions():
    f = Followups(questions=["Q1?", "Q2?", "Q3?", "Q4?"])
    assert len(f.questions) == 4


def test_followups_accepts_six_questions():
    f = Followups(questions=[f"Q{i}?" for i in range(6)])
    assert len(f.questions) == 6


def test_followups_rejects_three_questions():
    with pytest.raises(ValidationError):
        Followups(questions=["Q1?", "Q2?", "Q3?"])


def test_followups_rejects_seven_questions():
    with pytest.raises(ValidationError):
        Followups(questions=[f"Q{i}?" for i in range(7)])


def test_followups_rejects_empty_list():
    with pytest.raises(ValidationError):
        Followups(questions=[])


# ---------------------------------------------------------------------------
# ExtractionPayload
# ---------------------------------------------------------------------------


def test_extraction_payload_composes_three_parts():
    payload = ExtractionPayload(
        narrative_md="# Core idea\n\nNarrative goes here.",
        topic_card=TopicCard(**_valid_topic_card_kwargs()),
        followups=Followups(questions=["Q1?", "Q2?", "Q3?", "Q4?"]),
    )
    assert payload.narrative_md.startswith("# Core idea")
    assert payload.topic_card.extracted_title == "Three-call extraction"
    assert len(payload.followups.questions) == 4


def test_extraction_payload_roundtrip_preserves_nested_models():
    original = ExtractionPayload(
        narrative_md="Some narrative.",
        topic_card=TopicCard(**_valid_topic_card_kwargs()),
        followups=Followups(questions=["Q1?", "Q2?", "Q3?", "Q4?", "Q5?"]),
    )
    raw = original.model_dump_json()
    restored = ExtractionPayload.model_validate_json(raw)
    assert restored == original
