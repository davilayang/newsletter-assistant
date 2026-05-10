# packages/eval/src/eval/extraction_quality.py
"""Extraction quality evaluator.

Checks that sub-agent extraction results from fetch tools contain the expected
structured sections. The sub-agent prompt (extraction.txt) targets four
sections: Key Arguments, Important Quotes, Data/Examples, Author Conclusion.

A result missing sections or containing degenerate content (< 100 chars after
stripping HTML) indicates the sub-agent extraction failed or was truncated.

Scoring per fetch call:
    found/4 sections  → base score
    < 100 chars       → forced 0.3 (degenerate)
    final score       → mean across all fetch calls

NOTE: tool_calls.result is truncated at 4000 chars in agent.py:356. The
2000–3000-char extraction target usually fits, but ~30% of fetch_user_content
results currently hit the 4000 ceiling and are clipped. Lift the truncation
(see ai-plannings/2026-05-10_subagent-extraction-redesign.md §7 step 0) before
treating this evaluator's score as the canonical extraction-quality signal.
"""

import re

from knowledge.session_store import ToolCallRow

_SECTIONS = [
    re.compile(r"key arguments?", re.I),
    re.compile(r"important quotes?", re.I),
    re.compile(r"data (and )?examples?", re.I),
    re.compile(r"author.{0,5}conclusion", re.I),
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
        elif found < 3:
            violations.append(f"{tc.tool_name}: {found}/4 sections found")
        scores.append(section_score)
    return sum(scores) / len(scores), violations
