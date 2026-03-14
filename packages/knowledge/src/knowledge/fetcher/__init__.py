# knowledge/fetcher — Tiered article fetcher.
#
# Public API:
#   fetch_articles(urls) → dict[str, str]
#   fetch_and_cache(url, ...) → str
#   get_fetch_tiers(url) → list[(name, fn)]
#   source_key_for_url(url) → str

from knowledge.fetcher.orchestrator import fetch_and_cache, fetch_articles
from knowledge.fetcher.routing import get_fetch_tiers, source_key_for_url

__all__ = ["fetch_articles", "fetch_and_cache", "get_fetch_tiers", "source_key_for_url"]
