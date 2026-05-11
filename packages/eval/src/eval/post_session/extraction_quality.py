# packages/eval/src/eval/extraction_quality.py
"""Extraction quality evaluator.

Checks that sub-agent extraction results from fetch tools contain the expected
structured sections. The sub-agent prompt (extraction.txt) emits four
always-present sections (Core idea, What's new, Named concepts, Likely follow-up
questions) plus adaptive sections (Mechanism, Key claims) that appear when the
source supports them. This scorer anchors on the four always-present sections
plus the two highest-value adaptive sections — 6 total.

A result missing sections or containing degenerate content (< 100 chars after
stripping HTML) indicates the sub-agent extraction failed.

Scoring per fetch call:
    found/6 sections  → base score
    < 100 chars       → forced 0.3 (degenerate)
    final score       → mean across all fetch calls
"""

import re

from knowledge.session_store import ToolCallRow

_SECTIONS = [
    re.compile(r"core idea", re.I),
    re.compile(r"what'?s new", re.I),
    re.compile(r"named concepts", re.I),
    re.compile(r"likely follow-?up questions", re.I),
    re.compile(r"mechanism", re.I),
    re.compile(r"key claims", re.I),
]


def check_extraction_quality(tool_calls: list[ToolCallRow]) -> tuple[float, list[str]]:
    """Score whether fetch tool results contain expected structured sections.

    Args:
        tool_calls: All tool calls in the session.

    Returns:
        (score, violations) where score is the mean section-coverage ratio
        across all successful fetch calls. Returns 1.0 when no fetch calls exist.
    """
    fetch_tools = {"fetch_subscription_item", "fetch_user_content"}
    fetches = [
        tc
        for tc in tool_calls
        if tc.tool_name in fetch_tools and tc.result and not tc.is_error
    ]
    if not fetches:
        return 1.0, []
    scores: list[float] = []
    violations: list[str] = []
    for tc in fetches:
        found = sum(1 for pat in _SECTIONS if pat.search(tc.result))  # type: ignore[arg-type]
        section_score = found / len(_SECTIONS)
        content = re.sub(r"<[^>]+>", "", tc.result).strip()  # type: ignore[arg-type]
        if len(content) < 100:
            section_score = 0.3
            violations.append(
                f"{tc.tool_name}: degenerate extraction ({len(content)} chars)"
            )
        elif found < len(_SECTIONS) // 2:
            violations.append(
                f"{tc.tool_name}: {found}/{len(_SECTIONS)} sections found"
            )
        scores.append(section_score)
    return sum(scores) / len(scores), violations
