"""Re-export of `core.prompts` (extraction family) for the A/B harness.

The prompt files themselves live in `packages/core/src/core/prompts/extraction/`
because they're a runtime asset shared between the agent service and this
benchmark — see that package's `README.md` for the loader contract and the
labelled history convention.

This module exists to keep eval-side imports (`from
eval.benchmark.extraction.prompts import get_prompt, PROMPT_LABELS`) stable
without dragging the family-name argument into every caller.
"""

from core.prompts import PROMPT_LABELS as _ALL_PROMPT_LABELS
from core.prompts import _strip_design_notes
from core.prompts import get_prompt as _get_prompt


def get_prompt(label: str) -> str:
    """Return the extraction prompt for `label` (design notes stripped)."""
    return _get_prompt("extraction", label)


PROMPT_LABELS: tuple[str, ...] = _ALL_PROMPT_LABELS["extraction"]
"""All loadable extraction prompt labels (incl. the `"current"` meta-label)."""

__all__ = ["PROMPT_LABELS", "_strip_design_notes", "get_prompt"]
