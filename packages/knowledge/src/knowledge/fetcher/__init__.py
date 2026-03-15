# knowledge/fetcher — Tiered article fetcher.
#
# Public API:
#   fetch_medium_articles(urls) → dict[str, str]
#   fetch_and_cache_medium(url, ...) → str
#   fetch_and_cache_generic(url, ...) → str
#   get_fetch_tiers(url) → list[(name, fn)]
#   source_key_for_url(url) → str

from knowledge.fetcher.orchestrator import (
    fetch_and_cache_generic,
    fetch_and_cache_medium,
    fetch_medium_articles,
)
from knowledge.fetcher.routing import get_fetch_tiers, source_key_for_url

__all__ = [
    "fetch_and_cache_generic",
    "fetch_and_cache_medium",
    "fetch_medium_articles",
    "get_fetch_tiers",
    "source_key_for_url",
]
