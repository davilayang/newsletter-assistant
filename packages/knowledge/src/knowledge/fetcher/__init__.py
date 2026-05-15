# knowledge/fetcher — Unified content fetcher (articles, podcasts, YouTube).
#
# Public API:
#   fetch_and_cache(url, *, tiers, ...) → str
#   source_key_for_url(url) → str
#   tiers_for_url(url, *, web_default=None) → list[str]
#   is_medium_url(url) → bool

from knowledge.fetcher.arxiv_fetcher import is_arxiv_url
from knowledge.fetcher.orchestrator import (
    fetch_and_cache,
    is_medium_url,
    source_key_for_url,
    tiers_for_url,
)

__all__ = [
    "fetch_and_cache",
    "is_arxiv_url",
    "is_medium_url",
    "source_key_for_url",
    "tiers_for_url",
]
