# packages/eval/src/eval/tool_args.py
"""Tool argument validity evaluator.

Validates that required arguments for known tools are present, non-empty,
and structurally correct (e.g. URL fields pass a basic URL sanity check).
"""

import json
import re

from knowledge.session_store import ToolCallRow

_URL_RE = re.compile(r"^https?://\S{10,}$")

# Maps tool name to the list of argument fields that must be valid.
# save_note's `article_url` is fallback-only: when `content_ids` carries a real
# anchor, the source URL is resolved from the store, so an empty article_url is
# not a violation. Requiring it would keep pressuring the LLM to fabricate one.
REQUIRED_ARGS: dict[str, list[str]] = {
    "fetch_user_content": ["url"],
    "fetch_subscription_item": ["url"],
    "save_note": ["note_text"],
    "ask_about_content": ["content_id"],
}

# Fields whose value must be a well-formed URL.
_URL_FIELDS: frozenset[str] = frozenset({"url", "article_url"})


def check_tool_argument_validity(
    tool_calls: list[ToolCallRow],
) -> tuple[float, list[str]]:
    """Validate required tool call arguments for correctness.

    For each tool call whose name appears in ``REQUIRED_ARGS``:
    - Arguments must be valid JSON.
    - Each required field must be present and non-empty.
    - Fields named ``url`` or ``article_url`` must match a basic URL pattern.

    Args:
        tool_calls: All tool call rows for a session.

    Returns:
        (score, violations) — mean per-call pass rate; 1.0 if all valid.
    """
    violations: list[str] = []
    scores: list[float] = []

    for tc in tool_calls:
        required = REQUIRED_ARGS.get(tc.tool_name)
        if not required:
            continue

        try:
            args = json.loads(tc.arguments or "{}")
        except json.JSONDecodeError:
            violations.append(f"{tc.tool_name}: invalid JSON in arguments")
            scores.append(0.0)
            continue

        ok = True
        for field in required:
            val = args.get(field, "")
            if not val or not str(val).strip():
                violations.append(f"{tc.tool_name}: empty '{field}'")
                ok = False
            elif field in _URL_FIELDS and not _URL_RE.match(str(val).strip()):
                violations.append(f"{tc.tool_name}: malformed URL in '{field}'")
                ok = False

        # Non-required URL fields (e.g. save_note's fallback article_url) are
        # optional, but when supplied non-empty they must still be well-formed.
        for field in _URL_FIELDS:
            if field in required:
                continue
            val = str(args.get(field, "") or "").strip()
            if val and not _URL_RE.match(val):
                violations.append(f"{tc.tool_name}: malformed URL in '{field}'")
                ok = False

        scores.append(1.0 if ok else 0.0)

    if not scores:
        return 1.0, []
    return sum(scores) / len(scores), violations
