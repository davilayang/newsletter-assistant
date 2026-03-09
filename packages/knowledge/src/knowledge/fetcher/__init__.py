# knowledge/fetcher — Tiered article fetcher.
#
# Public API:
#   fetch_articles(urls) → dict[str, str]
#   fetch_and_cache(url, ...) → str

from knowledge.fetcher.orchestrator import fetch_and_cache, fetch_articles

__all__ = ["fetch_articles", "fetch_and_cache"]
