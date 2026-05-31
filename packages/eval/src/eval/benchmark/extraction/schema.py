"""Pydantic schemas for the extraction-prompt eval harness."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class ShapeTag(str, Enum):
    """Categorical tags describing what shape the source content has.

    Used by the adaptive-shape scorer to verify the extraction included
    sections the content supports and *omitted* sections it doesn't.
    See spec §5.1.
    """

    HAS_MECHANISM = "has_mechanism"
    HAS_ACTIONABLE_STEPS = "has_actionable_steps"
    HAS_NAMED_SPEAKERS = "has_named_speakers"
    HAS_QUOTABLE_CONTENT = "has_quotable_content"
    HAS_QUANTITATIVE_CLAIMS = "has_quantitative_claims"
    HAS_CONCRETE_EXAMPLES = "has_concrete_examples"
    IS_DIGEST = "is_digest"
    IS_NEWS_ROUNDUP = "is_news_roundup"
    IS_INSTRUCTIONAL = "is_instructional"


Split = Literal["dev", "held_out", "adversarial"]


class GoldenItem(BaseModel):
    """One entry in the golden fixture."""

    content_id: str
    source_key: str
    split: Split
    expected_shape_tags: list[ShapeTag]
    notes: str = ""


class ExtractionResult(BaseModel):
    """Single extraction-call result."""

    content_id: str
    prompt_label: str  # e.g. "current", "candidate"
    text: str
    input_tokens: int
    output_tokens: int
    duration_ms: float
    model: str
    cached_tokens: int = 0


class JudgeVerdict(BaseModel):
    """One LLM-as-judge call's structured output.

    `reasoning` is the chain-of-thought field; it comes FIRST in the LLM's JSON
    schema so the model writes its analysis before committing to a verdict.
    Optional with default "" for backward-compat with older result JSONs.
    """

    judge_id: str  # e.g. "gpt-4.1", "claude-sonnet-4-6"
    reasoning: str = ""
    winner: Literal["X", "Y", "tie"]
    confidence: Literal["high", "medium", "low"]
    reasons_for_winner: list[str] = Field(default_factory=list)
    reasons_against_loser: list[str] = Field(default_factory=list)
    loser_strengths_worth_keeping: list[str] = Field(default_factory=list)
    cached_tokens: int = 0


class ABVerdict(BaseModel):
    """Aggregated A/B result for one fixture item across N judges and swapped pairs."""

    content_id: str
    a_label: str
    b_label: str
    judges: list[str]
    raw_verdicts: list[JudgeVerdict]
    # Computed:
    a_wins: int = 0
    b_wins: int = 0
    ties: int = 0
    consistent_winner: Literal["A", "B", "tie", "inconsistent"] = "inconsistent"
