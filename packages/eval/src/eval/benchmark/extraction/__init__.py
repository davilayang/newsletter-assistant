"""Extraction-prompt A/B evaluation scaffolding.

Baselines the current sub-agent extraction prompt and A/B-compares candidate
prompts against it before shipping a change. Pipeline: extract both variants
against the same source, score by adaptive shape (`scorers.py`), judge with
two LLM judges using position-randomised swapped-pair voting (`judges/`,
`runner.py`), aggregate into per-item verdicts.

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
