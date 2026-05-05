# services/agent/src/agent/evaluators/content.py
"""Content quality evaluators.

Checks that the agent shortens article titles when speaking
(system prompt: "Always shorten article titles to a few key words").
"""

import json
import re

from knowledge.session_store import ToolCallRow, TurnRow

# Minimum title length (words) to check — short titles don't need shortening
_MIN_TITLE_WORDS = 6

# Tools that return content with article titles
_CONTENT_TOOLS = {"fetch_subscription", "fetch_subscription_item", "fetch_user_content"}


def _extract_titles_from_tool_results(tool_calls: list[ToolCallRow]) -> list[str]:
    """Extract article titles from tool call results."""
    titles = []
    for tc in tool_calls:
        if tc.tool_name not in _CONTENT_TOOLS or not tc.result:
            continue
        # Titles appear as: "Title Here" or 1. "Title Here" in results
        for match in re.finditer(r'"([^"]{20,})"', tc.result):
            title = match.group(1)
            if len(title.split()) >= _MIN_TITLE_WORDS:
                titles.append(title)
        # Also check save_note arguments for article_title
        if tc.tool_name == "save_note" and tc.arguments:
            try:
                args = json.loads(tc.arguments)
                title = args.get("article_title", "")
                if title and len(title.split()) >= _MIN_TITLE_WORDS:
                    titles.append(title)
            except (json.JSONDecodeError, AttributeError):
                pass
    return titles


def check_title_verbatim(
    tool_calls: list[ToolCallRow],
    turns: list[TurnRow],
) -> tuple[float, list[str]]:
    """Check that the agent shortens article titles when speaking.

    Extracts full article titles from tool call results, then checks
    if any appear verbatim in assistant speech turns.

    Returns:
        (score, violations) — score is proportion of titles that were shortened.
    """
    titles = _extract_titles_from_tool_results(tool_calls)
    if not titles:
        return 1.0, []

    assistant_speech = " ".join(t.content for t in turns if t.role == "assistant")

    violations = []
    for title in titles:
        if title in assistant_speech:
            violations.append(f'Full title spoken verbatim: "{title[:60]}"')

    shortened = len(titles) - len(violations)
    score = shortened / len(titles)
    return score, violations
