# knowledge/fetcher/validator.py
# Content validation — detects Cloudflare challenges, paywalls, and truncated pages.
# Extracted from medium.py so both fetcher tiers and parsers can use it publicly.

import re

_MIN_CONTENT_CHARS = 1000

_BLOCK_MARKERS = (
    "security verification",
    "performing security verification",
    "enable javascript and cookies",
    "checking if the site connection is secure",
    "cloudflare ray id",
    "page not found",
    # Medium paywall markers
    "this story is only available to medium members",
    "become a member to read this story",
    "read the rest of this story with a free account",
    "get access to this story",
    "create an account to read the full story",
    "member-only story",
)

_TRUNCATION_MARKERS = (
    "see more",
    "continue reading",
    "read the full article",
    "log in to continue",
    "log in to see more",
    "log in or sign up",
)

# Ellipsis at the very end of the body — `...` or `…` after any whitespace.
_ELLIPSIS_TAIL = re.compile(r"(\.\.\.|…)\s*$")

# Terminal sentence punctuation anywhere in the tail.
_TERMINAL_PUNCT = re.compile(r"[.!?]")


def is_valid_content(md: str) -> bool:
    """Return True if markdown looks like real article content (not a block page)."""
    if len(md.strip()) < _MIN_CONTENT_CHARS:
        return False
    lower = md.lower()
    return not any(marker in lower for marker in _BLOCK_MARKERS)


def is_likely_truncated(md: str) -> bool:
    """Heuristic: is this content cut off (paywalled, login-walled, or "see more")?

    True when any of:
      - A known "see more" / "log in to continue" marker appears
      - Body ends with an ellipsis (``...`` or ``…``)
      - Length ≥ 500 and the tail 200 chars have no terminal punctuation
        (``.!?``) — meaning a substantial body was cut off mid-flow

    Used by the orchestrator to log a warning so future debugging can spot
    silent truncations from general-purpose fetchers (Jina, Tavily) on
    sites that gate full content behind auth (Facebook, X, LinkedIn).
    """
    if not md:
        return False
    lower = md.lower()
    if any(marker in lower for marker in _TRUNCATION_MARKERS):
        return True
    tail = md.rstrip()[-200:]
    if _ELLIPSIS_TAIL.search(tail):
        return True
    # Short bodies (e.g. image-caption posts, hot takes) may legitimately
    # contain no terminal punctuation. Only flag the no-punctuation case
    # when the body is long enough that a missing `.!?` really does mean
    # a mid-flow cutoff. URLs / boilerplate footers following a real
    # sentence still leave a period in the tail.
    if len(md) < 500:
        return False
    return not _TERMINAL_PUNCT.search(tail)
