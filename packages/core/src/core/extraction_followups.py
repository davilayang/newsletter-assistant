# packages/core/src/core/extraction_followups.py
# Parser for the `Likely follow-up questions` section emitted by the v3
# extraction prompt. Lives in `core` (alongside `core/prompts/extraction/`,
# which defines the section structure) so any consumer — voice agent,
# MCP server, eval harness — can read the same shape without depending
# on the agent service.
#
# TODO: replace with structured-JSON parsing once the extraction prompt
# emits a `followup_questions: list[str]` field. A single section-name
# rename in the prompt silently breaks this parser today.

import re

# v3 section headers — used to detect where `Likely follow-up questions`
# ends. If the v3 prompt renames or reorders sections this set needs to
# track it (or we move to structured output, see module TODO).
_V3_SECTION_HEADERS = frozenset(
    {
        "core idea",
        "what's new or non-obvious",
        "named concepts and entities",
        "likely follow-up questions",
        "mechanism, method, or approach",
        "actionable takeaways",
        "key claims with supporting data",
        "notable quotes",
        "concrete examples or use cases",
    }
)

_FOLLOWUP_HEADER = re.compile(r"^likely follow-up questions\s*:\s*(.*)$", re.IGNORECASE)
# Strip a leading list marker: "1. ", "1) ", "- ", "* ", "• ", and the
# space-less variants ("1.", "-") some LLM outputs emit.
_BULLET_PREFIX = re.compile(r"^\s*(?:\d+[.)]\s*|[-*•]\s*)")
# Require at least one letter so we don't accept punctuation-only or
# whitespace-only lines as "questions".
_HAS_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def _is_section_header(line: str) -> bool:
    """True if `line` opens a known v3 section (not a follow-up question itself)."""
    stripped = line.strip()
    if ":" not in stripped:
        return False
    head, _, _ = stripped.partition(":")
    return head.strip().lower() in _V3_SECTION_HEADERS


def parse_followup_questions(extraction_text: str) -> list[str]:
    """Pull the `Likely follow-up questions` lines out of a v3 extraction.

    The v3 prompt emits plain text with section headers like
    ``Likely follow-up questions: …`` followed by 4–6 question lines.
    Lines may be numbered (``1. …``), bulleted (``- …``), or bare.

    Returns an empty list if the section is absent or contains no
    parseable question lines — callers should treat that as "no chips".
    """
    if not extraction_text:
        return []

    lines = extraction_text.splitlines()
    questions: list[str] = []
    in_section = False

    for raw in lines:
        line = raw.rstrip()
        if not in_section:
            m = _FOLLOWUP_HEADER.match(line.strip())
            if m:
                in_section = True
                inline = m.group(1).strip()
                # The header sometimes carries the first question on the same
                # line (e.g. ``Likely follow-up questions: How does X work?``).
                if inline:
                    cleaned = _BULLET_PREFIX.sub("", inline).strip()
                    if cleaned and _HAS_LETTER.search(cleaned):
                        questions.append(cleaned)
            continue

        # In-section: stop at the next known section header.
        if _is_section_header(line):
            break

        cleaned = _BULLET_PREFIX.sub("", line).strip()
        if cleaned and _HAS_LETTER.search(cleaned):
            questions.append(cleaned)

    return questions
