# knowledge/fetcher — Dispatcher in front of kp's standalone fetcher service.
#
# Public API:
#   fetch_and_cache(url, *, tiers, ...) → str
#   source_key_for_url(url) → str
#   tiers_for_url(url) → list[TierName]
#   is_medium_url(url) → bool
#   is_arxiv_url(url) → bool  (re-export from url_kinds for callers)

from knowledge.fetcher.orchestrator import (
    fetch_and_cache,
    is_medium_url,
    source_key_for_url,
    tiers_for_url,
)
from knowledge.fetcher.url_kinds import is_arxiv_url

__all__ = [
    "fetch_and_cache",
    "is_arxiv_url",
    "is_medium_url",
    "source_key_for_url",
    "tiers_for_url",
]
