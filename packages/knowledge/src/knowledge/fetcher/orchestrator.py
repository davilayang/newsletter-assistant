# knowledge/fetcher/orchestrator.py
# Waterfall fetch logic for article/media content.
#
# Single entry point: fetch_and_cache(url, *, tiers, ...) → str
# Tier order is the caller's responsibility — subscriptions read it from
# `cfg["fetch_tiers"]`; ad-hoc URL callers pick per URL kind.

import logging

from collections.abc import Callable
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from core.config import settings
from core.registry import KNOWN_TIERS, load_subscriptions

from knowledge import store

from . import (
    arxiv_fetcher,
    facebook_scraper3,
    facebook_scraper_api4,
    jina,
    podcast,
    rapid_api,
    tavily,
    youtube_api,
)
from .data_models import FetchResult
from .validator import is_likely_truncated

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Source-aware routing
# ---------------------------------------------------------------------------


# Module-level snapshot bound at import time. `load_subscriptions.cache_clear()`
# does NOT refresh this — tests that mutate the YAML must monkeypatch this
# constant directly.
_MEDIUM_DOMAINS: set[str] = set(
    load_subscriptions().get("medium", {}).get("type_attrs", {}).get("domains", [])
)


def is_medium_url(url: str) -> bool:
    """Check if a URL belongs to a Medium-hosted domain."""
    try:
        hostname = urlparse(url).hostname or ""
    except Exception:
        return False
    hostname = hostname.removeprefix("www.")
    return hostname in _MEDIUM_DOMAINS


def normalize_url(url: str) -> str:
    """Strip query parameters and fragments from a URL.

    YouTube URLs keep the ``v`` param since it identifies the video.
    """
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").removeprefix("www.")

    # YouTube: preserve the video ID query parameter.
    # youtu.be is excluded — its video ID lives in the path, not ?v=.
    if hostname in ("youtube.com", "m.youtube.com", "music.youtube.com"):
        v = parse_qs(parsed.query).get("v", [""])[0]
        query = urlencode({"v": v}) if v else ""
        return urlunparse(parsed._replace(query=query, fragment="")).rstrip("/")

    # arXiv: canonicalise /pdf/<id>[vN][.pdf] and bare /<id> to /abs/<id> so a
    # paper's PDF and abs URL share one cache entry. Version suffix is dropped.
    # Netloc is lowercased — without this, "ARXIV.ORG" produces a distinct
    # cache key from "arxiv.org" despite is_arxiv_url accepting both.
    if hostname.endswith("arxiv.org") and arxiv_fetcher.is_arxiv_url(url):
        try:
            arxiv_id = arxiv_fetcher.extract_arxiv_id(url)
            new = parsed._replace(
                netloc=(parsed.netloc or "").lower(),
                path=f"/abs/{arxiv_id}",
                query="",
                fragment="",
            )
            return urlunparse(new).rstrip("/")
        except ValueError:
            pass  # fall through to generic normalisation

    return urlunparse(parsed._replace(query="", fragment="")).rstrip("/")


def source_key_for_url(url: str) -> str:
    """Derive a source_key from a URL for storage purposes."""
    if youtube_api.is_youtube_url(url):
        return "youtube"
    if podcast.is_audio_url(url):
        return "podcast"
    if arxiv_fetcher.is_arxiv_url(url):
        return "arxiv"
    if is_medium_url(url):
        return "medium"
    if facebook_scraper_api4.is_facebook_url(url):
        return "facebook"
    return "web"


FetchTier = tuple[str, Callable[[str], FetchResult]]


# URL kind → ordered tier list. Single source of truth for "what tiers handle
# this URL kind" — consulted by ad-hoc callers (fetch_user_content) and by the
# subscription path when a digest links out to a specialised domain (e.g. a
# TLDR newsletter linking to a medium.com or arxiv.org URL).
#
# "web" is the catch-all for URLs with no specialised handler. The subscription
# path overrides this with its declared cfg["fetch_tiers"] so each subscription
# can pick its own generic-URL fallback.
_TIERS_BY_URL_KIND: dict[str, list[str]] = {
    "youtube": ["youtube_captions"],
    "podcast": ["groq_whisper"],
    "medium": ["jina", "rapidapi"],
    "arxiv": ["arxiv", "jina"],
    "facebook": ["facebook_scraper_api4", "facebook_scraper3"],
    "web": ["jina", "tavily"],
}


def tiers_for_url(url: str, *, web_default: list[str] | None = None) -> list[str]:
    """Return the ordered tier list for ``url`` based on its URL kind.

    For specialised kinds (youtube/podcast/medium/arxiv/facebook) the result is
    fixed — `_TIERS_BY_URL_KIND` is the single source of truth. For generic
    "web" URLs the caller may pass ``web_default`` to override (e.g. a
    subscription's declared `fetch_tiers`); if not provided, the generic
    `[jina, tavily]` chain is used.

    Always returns a fresh list — safe for callers to mutate.
    """
    kind = source_key_for_url(normalize_url(url))
    if kind == "web" and web_default is not None:
        return list(web_default)
    return list(_TIERS_BY_URL_KIND[kind])


# Tier name → fetcher function. Subscription configs declare ordered tier
# lists by these names in subscriptions.yaml; the orchestrator looks them up
# here at fetch time. The set of valid tier names lives in
# core.registry.KNOWN_TIERS; the assert below catches drift between the
# two at startup.
_TIER_FETCHERS: dict[str, Callable[[str], FetchResult]] = {
    "youtube_captions": youtube_api.fetch,
    "groq_whisper": podcast.fetch,
    "jina": jina.fetch,
    "rapidapi": rapid_api.fetch,
    "tavily": tavily.fetch,
    "arxiv": arxiv_fetcher.fetch,
    "facebook_scraper_api4": facebook_scraper_api4.fetch,
    "facebook_scraper3": facebook_scraper3.fetch,
}

# Drift check — fail loudly at module load if KNOWN_TIERS and _TIER_FETCHERS
# disagree. Adding/removing a tier must touch both in the same commit.
assert set(_TIER_FETCHERS.keys()) == KNOWN_TIERS, (
    f"tier registry drift between core.registry.KNOWN_TIERS "
    f"({sorted(KNOWN_TIERS)}) and orchestrator._TIER_FETCHERS "
    f"({sorted(_TIER_FETCHERS.keys())})"
)


def _is_tier_available(name: str) -> bool:
    """Return False when a tier needs an API key that isn't configured."""
    if name in ("rapidapi", "facebook_scraper_api4", "facebook_scraper3"):
        return bool(settings.rapidapi_key)
    if name == "tavily":
        return bool(settings.tavily_api_key)
    return True


def _resolve_named_tiers(names: list[str]) -> list[FetchTier]:
    """Map tier names to (name, fetcher) pairs, raising on unknown names and
    dropping tiers whose API key isn't configured.

    Unknown names are caught at YAML load via core.registry's validator; this
    raise is a backstop for ad-hoc callers (tests, internal direct calls).
    """
    result: list[FetchTier] = []
    for name in names:
        fetcher = _TIER_FETCHERS.get(name)
        if fetcher is None:
            raise ValueError(
                f"unknown fetch tier {name!r}; valid tiers: {sorted(KNOWN_TIERS)}"
            )
        if not _is_tier_available(name):
            logger.info("tier %r unavailable (missing API key) — skipping", name)
            continue
        result.append((name, fetcher))
    return result


# ---------------------------------------------------------------------------
# Unified fetch + cache
# ---------------------------------------------------------------------------


def fetch_and_cache(
    url: str,
    *,
    tiers: list[str],
    title: str = "",
    author: str = "",
    content_date: date | None = None,
    newsletter_id: int | None = None,
    source_key: str | None = None,
    content_origin: str = "newsletter",
) -> str:
    """Fetch ``url`` through an ordered tier list, persist, and return content.

    ``tiers`` is required — every caller must declare its tier policy
    explicitly (no implicit URL-category fallback). For subscriptions this
    comes from ``cfg["fetch_tiers"]``; for ad-hoc URLs (e.g. ``fetch_user_content``)
    the caller decides per URL kind.

    ``source_key`` is the value stored on the row (e.g. ``"super_data_science"``).
    """
    url = normalize_url(url)
    src_key = source_key or source_key_for_url(url)
    content_id = store.make_content_id(src_key, url)

    # Check cache — by content_id first, then by URL to catch cross-source duplicates
    # (e.g. a Medium article fetched via fetch_user_content would have content_id
    # "web::<url>" but may already exist as "medium::<url>")
    cached = store.get_content_by_id(content_id)
    if not cached or not cached.content_md:
        cached = store.get_content_by_url(url)
    if cached and cached.content_md:
        logger.info("fetch_and_cache: cache hit for %s", cached.content_id)
        return cached.content_md

    tier_specs = _resolve_named_tiers(tiers)
    content = ""
    # Pre-initialise loop vars so the persist step below stays defined even if
    # tiers is empty (would only happen on a misconfigured routing key).
    tier_name: str | None = None
    i = -1
    tier_errors: dict[str, str] = {}

    for i, (tier_name, fetcher) in enumerate(tier_specs):
        logger.info("fetch_and_cache: trying tier %s for %s", tier_name, url)
        try:
            result = fetcher(url)
        except Exception as exc:
            # Safety net: tiers should catch their own exceptions and return
            # FetchResult(error=…). This path means a tier leaked.
            # Cap reason — see jina.py for rationale.
            reason = f"{type(exc).__name__}: {exc}"[:300]
            logger.error(
                "fetch_and_cache: tier %s raised for %s — %s",
                tier_name,
                url,
                reason,
                exc_info=True,
            )
            result = FetchResult(error=reason)

        content = result.content
        if not title and result.title:
            title = result.title
        if not author and result.author:
            author = result.author

        if content:
            logger.info(
                "fetch_and_cache: tier %s success for %s (%d chars)",
                tier_name,
                url,
                len(content),
            )
            # Surface silent truncation from general-purpose fetchers (Jina,
            # Tavily) on sites that gate full content behind auth (Facebook,
            # X, LinkedIn). Doesn't reject — agent still gets *something*.
            if is_likely_truncated(content):
                logger.warning(
                    "fetch_and_cache: tier %s content for %s looks truncated "
                    "(ends mid-sentence or with 'see more'). Consider a "
                    "dedicated fetcher for this domain.",
                    tier_name,
                    url,
                )
            break
        else:
            tier_errors[tier_name] = result.error or "empty result"
            logger.warning(
                "fetch_and_cache: tier %s returned empty for %s (%s)",
                tier_name,
                url,
                tier_errors[tier_name],
            )

    scrape_status = "full" if content else "snippet_only"
    successful_tier = tier_name if content else None
    attempts = i + 1  # number of tiers tried

    if not content:
        summary = (
            ", ".join(f"{t}={r}" for t, r in tier_errors.items()) or "no tiers ran"
        )
        logger.warning("fetch_and_cache: all tiers failed for %s — %s", url, summary)

    # Persist to store (even on failure, to record the attempt with metadata)
    store.upsert_content_result(
        content_id=content_id,
        source_key=src_key,
        content_date=content_date,
        title=title,
        content_md=content,
        author=author,
        url=url,
        scrape_status=scrape_status,
        fetch_tier=successful_tier,
        fetch_attempts=attempts,
        newsletter_id=newsletter_id,
        content_origin=content_origin,
    )

    return content
