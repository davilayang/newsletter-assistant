"""Extraction-prompt A/B evaluation scaffolding.

Implements §5 of `ai-plannings/2026-05-10_subagent-extraction-redesign.md`.
Lets us baseline the current sub-agent extraction prompt and A/B compare
candidate prompts against it before shipping a change.

This module is the framework. Specific scorers + the full A/B run live in:
- `scorers.py` — deterministic scorers (adaptive_shape today; more later)
- `judges/` — LLM-as-judge implementations (one per provider)
- `runner.py` — orchestrator
"""

from .schema import (
    ABVerdict,
    ExtractionResult,
    GoldenItem,
    JudgeVerdict,
    ShapeTag,
)

__all__ = [
    "ABVerdict",
    "ExtractionResult",
    "GoldenItem",
    "JudgeVerdict",
    "ShapeTag",
]
