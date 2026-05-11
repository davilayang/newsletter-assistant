"""Versioned extraction prompts — the single source of truth.

Both the runtime sub-agent (`services/agent/src/agent/tools/_common.py`) and
the offline A/B harness (`packages/eval/src/eval/benchmark/extraction/`)
load prompts through this module. Production selects which version it runs
via `Settings.extraction_prompt_label` (env: `EXTRACTION_PROMPT_LABEL`,
default `v3`).

Files live next to this module as `<label>.md`. Each file may carry a
markdown design-notes header at the top; everything above the first
`\\n---\\n` separator is stripped before the prompt reaches the LLM.

Adding a new variant: drop `<label>.md` here. `PROMPT_LABELS` discovers
it automatically. To make it production, set `EXTRACTION_PROMPT_LABEL=<label>`.

The meta-label `"current"` resolves dynamically to whatever
`settings.extraction_prompt_label` says — useful for the eval CLI so an
A/B against "the current production prompt" doesn't need to track version
bumps.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

_PROMPTS_DIR = Path(__file__).parent
_NOTES_SEPARATOR = "\n---\n"


def _strip_design_notes(text: str) -> str:
    """Return the prompt body, discarding the design-notes header if present.

    The separator must be on its own line (`\\n---\\n`) so HRs that appear
    inside a prompt body aren't mis-detected.
    """
    if _NOTES_SEPARATOR not in text:
        return text
    _, body = text.split(_NOTES_SEPARATOR, 1)
    return body.lstrip()


def _resolve_label(label: str) -> str:
    if label != "current":
        return label
    from core.config import settings

    return settings.extraction_prompt_label


@lru_cache(maxsize=None)
def get_prompt(label: str) -> str:
    """Return the prompt text for a label, with design-note headers stripped.

    Cached — files are read at most once per process. The `"current"` meta-label
    resolves through `settings.extraction_prompt_label` and is NOT cached under
    that name (the resolved version is cached on its own key).
    """
    resolved = _resolve_label(label)
    path = _PROMPTS_DIR / f"{resolved}.md"
    if not path.exists():
        raise KeyError(
            f"unknown extraction prompt label: {resolved!r} (no file at {path})"
        )
    return _strip_design_notes(path.read_text())


def _discover() -> tuple[str, ...]:
    return tuple(sorted(p.stem for p in _PROMPTS_DIR.glob("*.md")))


PROMPT_LABELS: tuple[str, ...] = ("current",) + _discover()
"""All loadable labels. `"current"` is a meta-label resolved at call time;
the rest are real `<label>.md` files in this directory."""

__all__ = ["PROMPT_LABELS", "get_prompt"]
