# knowledge/fetcher/validator.py
# Content validation — detects Cloudflare challenges, paywalls, and truncated pages.
# Extracted from medium.py so both fetcher tiers and parsers can use it publicly.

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


def is_valid_content(md: str) -> bool:
    """Return True if markdown looks like real article content (not a block page)."""
    if len(md.strip()) < _MIN_CONTENT_CHARS:
        return False
    lower = md.lower()
    return not any(marker in lower for marker in _BLOCK_MARKERS)
