# packages/eval/src/eval/content_value.py
"""Content value chain evaluator.

Measures per-article engagement depth: what the user did after fetching
an article. More actions = more valuable content.

Engagement tiers:
    fetch → ask_about → save_note/index  = 1.0  (full engagement)
    fetch → save_note/index              = 0.75 (immediate value)
    fetch → ask_about_content            = 0.50 (interested, not saved)
    fetch → nothing                      = 0.0  (skimmed or not useful)

This is an analytics metric (Datasette dashboard), not a Langfuse score.
Per-session values are noisy at ~9 sessions/day — use 7-day rolling average.
"""

import json
import re

from knowledge.session_store import ToolCallRow

_FETCH_TOOLS = frozenset({"fetch_subscription_item", "fetch_user_content"})
_ASK_TOOL = "ask_about_content"
_SAVE_TOOLS = frozenset({"save_note", "index_content"})


def _extract_content_id(tc: ToolCallRow) -> str:
    """Extract a content identifier from a fetch tool call."""
    # Try to get content_id from result (format: "[content_id: xxx] ...")
    if tc.result:
        match = re.search(r"\[content_id:\s*([^\]]+)\]", tc.result)
        if match:
            return match.group(1).strip()
    # Fall back to URL from arguments
    if tc.arguments:
        try:
            args = json.loads(tc.arguments)
            return args.get("url", "") or args.get("article_url", "")
        except (json.JSONDecodeError, AttributeError):
            pass
    return f"unknown-{tc.id}"


def check_content_value_chain(
    tool_calls: list[ToolCallRow],
) -> tuple[float, list[str]]:
    """Score per-article engagement depth.

    Returns:
        (score, details) — score is average engagement tier across fetched
        articles. details lists each article and its chain.
    """
    # Build per-article action sets from tool call sequence
    articles: dict[str, set[str]] = {}
    current_content_id: str | None = None

    for tc in tool_calls:
        if tc.is_error:
            continue
        if tc.tool_name in _FETCH_TOOLS:
            current_content_id = _extract_content_id(tc)
            articles.setdefault(current_content_id, set()).add("fetch")
        elif tc.tool_name == _ASK_TOOL and current_content_id:
            articles.setdefault(current_content_id, set()).add("ask")
        elif tc.tool_name in _SAVE_TOOLS and current_content_id:
            articles.setdefault(current_content_id, set()).add("save")

    if not articles:
        return 1.0, []

    scores: list[float] = []
    details: list[str] = []
    for content_id, actions in articles.items():
        has_save = "save" in actions
        has_ask = "ask" in actions

        if has_save and has_ask:
            tier = 1.0
            label = "fetch→ask→save"
        elif has_save:
            tier = 0.75
            label = "fetch→save"
        elif has_ask:
            tier = 0.50
            label = "fetch→ask"
        else:
            tier = 0.0
            label = "fetch→nothing"

        scores.append(tier)
        short_id = content_id[:60] if len(content_id) > 60 else content_id
        details.append(f"[{label}={tier}] {short_id}")

    avg_score = sum(scores) / len(scores)
    return avg_score, details
