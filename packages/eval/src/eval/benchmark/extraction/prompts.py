"""Re-export of `core.extraction_prompts` for the A/B harness.

The prompt files themselves live in `packages/core/src/core/extraction_prompts/`
because they're a runtime asset shared between the agent service and this
benchmark — see that package for the labelled history and the loader.

This module exists to keep eval-side imports (`from
eval.benchmark.extraction.prompts import get_prompt`) stable; everything is a
passthrough.
"""

from __future__ import annotations

from core.extraction_prompts import (
    PROMPT_LABELS,
    _strip_design_notes,
    get_prompt,
)

__all__ = ["PROMPT_LABELS", "_strip_design_notes", "get_prompt"]
