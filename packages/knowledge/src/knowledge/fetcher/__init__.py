# knowledge/fetcher — Unified content fetcher (articles, podcasts, YouTube).
#
# Public API:
#   fetch_and_cache(url, ...) → str
#   get_fetch_tiers(src_key) → list[(name, fn)]
#   source_key_for_url(url) → str
#   is_medium_url(url) → bool

from knowledge.fetcher.orchestrator import (
    fetch_and_cache,
    get_fetch_tiers,
    is_medium_url,
    source_key_for_url,
)

__all__ = [
    "fetch_and_cache",
    "get_fetch_tiers",
    "is_medium_url",
    "source_key_for_url",
]
