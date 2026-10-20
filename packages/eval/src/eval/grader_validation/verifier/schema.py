from typing import Literal

from pydantic import BaseModel, Field

Expect = Literal["grounded", "hedge", "refuse"]
Split = Literal["dev", "held_out", "adversarial", "layer1_gap"]


class VerifierItem(BaseModel):
    """One golden entry: run the real verifier + sub-agent against one
    (content, question)."""

    content_id: str
    question: str
    expect: Expect
    split: Split
    note: str = ""


class ItemScore(BaseModel):
    """Per-item result of one verifier run, scored against the item's expectation."""

    content_id: str
    question: str
    split: Split
    expect: Expect
    outcome: Expect
    spoken_valid: bool  # render_verified_reply produced a non-empty spoken string
    matched_expectation: bool  # outcome == expect AND spoken_valid
    is_over_refusal: bool  # expect=grounded, spoke hedge/refuse (excludes layer1_gap)
    is_refusal_miss: bool  # expect=refuse, spoke grounded/hedge (excludes layer1_gap)


class VerifierEvalReport(BaseModel):
    """Aggregate of a run. No live component gates on these rates anymore
    (ask_about_content is observe-only) — they're the offline lexical-baseline
    measurement a future semantic verifier will be compared against."""

    over_refusal_rate: float
    refusal_miss_rate: float
    suspected_false_pass: int = (
        0  # Task 6 diagnostic; 0 until the entailment probe runs
    )
    per_item: list[ItemScore] = Field(default_factory=list)
