"""Deterministic scorers — no LLM calls.

Today: just adaptive-shape (per spec §5.2). The LLM-graded scorers
(faithfulness, hallucinated-detail, coverage, useful-for-learner,
recall-handle-quality, injection-robustness) are stubbed for follow-up PRs
to keep this scaffolding reviewable.

Schema assumption
-----------------
This scorer's section-name patterns target the CANDIDATE schema (the
new prompt being tested). It will systematically under-score the legacy
production prompt (`current`), which uses a different four-section schema
(Key Arguments / Important Quotes / Data and Examples / Author's Conclusion).
That's by design — for the legacy prompt, use the existing
`packages/eval/src/eval/extraction_quality.py`.
"""

from __future__ import annotations

import re

from .schema import GoldenItem, ShapeTag

# Each tag → (header_anchor_regex, ordered list of all known section headers).
# To detect "section is filled", we find the header, then check that the slice
# between this header's colon and the NEXT header (or EOF) contains
# non-whitespace content. This handles both inline (`Mechanism: foo`) and
# next-line (`Mechanism:\nfoo`) formats, and correctly treats the "skip cleanly"
# pattern (`Mechanism:` immediately followed by another header) as empty.
_HEADER_REGEXES: dict[ShapeTag, re.Pattern[str]] = {
    ShapeTag.HAS_MECHANISM: re.compile(
        r"^Mechanism[^:\n]*:", re.MULTILINE | re.IGNORECASE
    ),
    ShapeTag.HAS_ACTIONABLE_STEPS: re.compile(
        r"^Actionable[^:\n]*:", re.MULTILINE | re.IGNORECASE
    ),
    ShapeTag.HAS_QUOTABLE_CONTENT: re.compile(
        r"^Notable quotes[^:\n]*:", re.MULTILINE | re.IGNORECASE
    ),
    ShapeTag.HAS_QUANTITATIVE_CLAIMS: re.compile(
        r"^Key claims[^:\n]*:", re.MULTILINE | re.IGNORECASE
    ),
    ShapeTag.HAS_CONCRETE_EXAMPLES: re.compile(
        r"^Concrete examples[^:\n]*:", re.MULTILINE | re.IGNORECASE
    ),
}

# Any known section header — used as a "stop" boundary when measuring whether
# the section we just matched actually has content following it.
_ANY_HEADER = re.compile(
    r"^(Content type|Core idea|What's new|Named concepts|Likely follow-up|"
    r"Mechanism|Actionable|Notable quotes|Key claims|Concrete examples)"
    r"[^:\n]*:",
    re.MULTILINE | re.IGNORECASE,
)


def _section_has_content(text: str, header_match: re.Match[str]) -> bool:
    """Is there non-whitespace content between this header's colon and the next header (or EOF)?"""
    body_start = header_match.end()
    next_header = _ANY_HEADER.search(text, pos=body_start)
    body_end = next_header.start() if next_header else len(text)
    return bool(text[body_start:body_end].strip())


def adaptive_shape_score(
    extraction_text: str, item: GoldenItem
) -> tuple[float, list[str]]:
    """Penalise both:
      - missing section when the golden tag says it should be present
      - present section when the tag says it should not be

    Returns (score in [0, 1], violation strings).

    F8 / F13 surfaced that the missing-when-applicable side is the more
    dangerous failure mode (the model defaults to skip), so the scorer treats
    the two sides symmetrically here and lets aggregation upstream weight them.
    """
    expected = set(item.expected_shape_tags)
    violations: list[str] = []
    correct = 0
    total = 0
    for tag, header_re in _HEADER_REGEXES.items():
        header = header_re.search(extraction_text)
        present = header is not None and _section_has_content(extraction_text, header)
        should_be_present = tag in expected
        total += 1
        if present == should_be_present:
            correct += 1
        elif should_be_present and not present:
            violations.append(f"missing section for {tag.value}")
        else:
            violations.append(f"unexpected section for {tag.value}")
    return (correct / total if total else 1.0), violations
