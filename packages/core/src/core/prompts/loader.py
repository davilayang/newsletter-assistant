"""Loader for the versioned prompt families that ship inside this package.

Each subdirectory under `core/prompts/` is a prompt *family* (`main_agent`,
`session_summary`, `articulation`, `ask_about_content`). Files inside a family
are labelled markdown — `v1.md`, `v2.md`, etc. The active label per family is
selected via Settings:

    - main_agent:       Settings.main_agent_prompt_label                (env MAIN_AGENT_PROMPT_LABEL)
    - session_summary:  Settings.session_summary_prompt_label           (env SESSION_SUMMARY_PROMPT_LABEL)
    - articulation:     Settings.articulation_coach_prompt_label        (env ARTICULATION_COACH_PROMPT_LABEL)
    - ask_about_content: Settings.ask_about_content_prompt_label         (env ASK_ABOUT_CONTENT_PROMPT_LABEL)

Two kinds of author-facing text are stripped by `get_prompt()` before the
prompt reaches the LLM: the markdown design-notes header at the top of each
`<label>.md` (everything above the first `\\n---\\n` separator), and any HTML
comment (`<!-- ... -->`) in the body, which is how a prompt author raises a
question beside the rule it is about. See `README.md` alongside this file.

The public surface (`get_prompt`, `discover_labels`, `PROMPT_LABELS`,
`strip_design_notes`) is re-exported from `core.prompts.__init__`. Callers
import `from core.prompts import get_prompt`, never `from core.prompts.loader`.
"""

import re

from pathlib import Path
from types import MappingProxyType
from typing import Final, Mapping

_PROMPTS_DIR = Path(__file__).parent
_NOTES_SEPARATOR: Final[str] = "\n---\n"
# Author asides live beside the rule they question; `re.DOTALL` so a comment
# may wrap across lines the way a sentence does.
_HTML_COMMENT: Final[re.Pattern[str]] = re.compile(r"<!--.*?-->", re.DOTALL)

_SETTINGS_FIELD_FOR_FAMILY: Final[Mapping[str, str]] = MappingProxyType(
    {
        "main_agent": "main_agent_prompt_label",
        "session_summary": "session_summary_prompt_label",
        "articulation": "articulation_coach_prompt_label",
        "ask_about_content": "ask_about_content_prompt_label",
    }
)


def strip_design_notes(text: str) -> str:
    """Return the prompt body, discarding the design-notes header and any
    HTML comments in the body.

    The separator must be on its own line (`\\n---\\n`) so HRs inside a
    prompt body aren't mis-detected.

    `<!-- ... -->` is an author's aside to whoever edits the prompt — a question
    about whether a rule earns its place — and the model must never receive it.
    The header covers the file as a whole, a comment covers one clause; both
    strip here, so there is one place to change rather than two.
    """
    if _NOTES_SEPARATOR in text:
        _, text = text.split(_NOTES_SEPARATOR, 1)
    return _HTML_COMMENT.sub("", text).lstrip()


def _resolve_label(family: str, label: str) -> str:
    if label != "current":
        return label
    if family not in _SETTINGS_FIELD_FOR_FAMILY:
        raise KeyError(f"unknown prompt family: {family!r}")
    from core.config import settings

    return getattr(settings, _SETTINGS_FIELD_FOR_FAMILY[family])


def get_prompt(family: str, label: str) -> str:
    """Return the prompt text for `(family, label)`, design notes stripped.

    `label="current"` resolves to the active per-family Settings label
    (handy for eval CLIs A/B-ing against "whatever production runs") and
    is re-resolved on every call — monkeypatching `settings.<field>` in
    tests is observed immediately. Not cached: every callsite today reads
    each prompt once at module import; caching `("current", …)` keys
    would freeze the resolved label into the cache, defeating the
    meta-label, so the simpler design is "no cache."
    """
    resolved = _resolve_label(family, label)
    # Not `path.exists()`: any file in the family directory would then be
    # loadable by name, so a doc filed beside the prompts could be sent to the
    # model as the whole system prompt.
    if resolved not in discover_labels(family):
        path = _PROMPTS_DIR / family / f"{resolved}.md"
        raise KeyError(
            f"unknown prompt: family={family!r} label={resolved!r} "
            f"({'not a label — see discover_labels' if path.exists() else f'no file at {path}'})"
        )
    return strip_design_notes(
        (_PROMPTS_DIR / family / f"{resolved}.md").read_text(encoding="utf-8")
    )


def prompt_path(family: str, label: str) -> Path:
    """The file backing `(family, label)`, with `label="current"` resolved.

    For readers that need the RAW file rather than the model-facing body:
    `get_prompt` strips HTML comments, which would take the
    `<!-- policy_id: ... -->` anchors with them. The eval ledger and the
    policy-id wiring test both read those anchors, and both hardcoded a
    filename until a label bump silently desynchronised them from the
    default — the ledger reported a live rule as unguarded and the test
    failed outright. One resolver, so a bump moves every reader at once.

    Does not check existence: a caller wanting the body should use
    `get_prompt`, which validates against `discover_labels`.
    """
    return _PROMPTS_DIR / family / f"{_resolve_label(family, label)}.md"


def discover_labels(family: str) -> tuple[str, ...]:
    """All real `<label>.md` files in this family, sorted lexicographically.

    ALL-CAPS stems are documentation (`README`, `WORKBOOK`), not labels, and
    `get_prompt` refuses anything absent here. Version labels (`v9`,
    `v4-no-policy`, `coach_v1`) are never ALL-CAPS, so the two cannot collide.
    """
    return tuple(
        sorted(
            p.stem for p in (_PROMPTS_DIR / family).glob("*.md") if not p.stem.isupper()
        )
    )


PROMPT_LABELS: dict[str, tuple[str, ...]] = {
    family: ("current",) + discover_labels(family)
    for family in _SETTINGS_FIELD_FOR_FAMILY
}
"""All loadable labels per family. `"current"` is a meta-label resolved at
call time; the rest are real `<label>.md` files in the family directory."""
