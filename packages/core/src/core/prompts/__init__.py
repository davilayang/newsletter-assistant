# core/prompts/__init__.py
# Public re-export surface for the prompt loader. Loader logic lives in
# `loader.py`; this module keeps the `__init__` empty of logic so the
# package follows the same shape as `core/llm` and `core/gmail` —
# `__init__.py` is either empty or a curated re-export, never code.

from .loader import (
    PROMPT_LABELS,
    discover_labels,
    get_prompt,
    strip_design_notes,
)

__all__ = ["PROMPT_LABELS", "discover_labels", "get_prompt", "strip_design_notes"]
