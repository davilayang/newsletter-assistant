# knowledge/fetcher/orchestrator.py
# Waterfall fetch logic for article/media content.
#
# Single entry point: fetch_and_cache(url, ...) → str
# Source-aware tier routing is built-in (Medium vs generic URLs).

import logging

from collections.abc import Callable
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from core.config import settings
from core.registry import KNOWN_TIERS, load_subscriptions

from knowledge import store

from . import jina, podcast, rapid_api, tavily, youtube_api
from .data_models import FetchResult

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

    return urlunparse(parsed._replace(query="", fragment="")).rstrip("/")


def source_key_for_url(url: str) -> str:
    """Derive a source_key from a URL for storage purposes."""
    if youtube_api.is_youtube_url(url):
        return "youtube"
    if podcast.is_audio_url(url):
        return "podcast"
    if is_medium_url(url):
        return "medium"
    return "web"


FetchTier = tuple[str, Callable[[str], FetchResult]]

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
    if name == "rapidapi":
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


def get_fetch_tiers(src_key: str) -> list[FetchTier]:
    """Fallback URL-category routing for ad-hoc URLs without a subscription cfg.

    YouTube:  youtube_captions (single tier)
    Podcast:  groq_whisper (single tier)
    Medium:   Jina → RapidAPI
    Web:      Jina → Tavily
    """
    if src_key == "youtube":
        return _resolve_named_tiers(["youtube_captions"])
    if src_key == "podcast":
        return _resolve_named_tiers(["groq_whisper"])
    if src_key == "medium":
        return _resolve_named_tiers(["jina", "rapidapi"])
    return _resolve_named_tiers(["jina", "tavily"])


# ---------------------------------------------------------------------------
# Unified fetch + cache
# ---------------------------------------------------------------------------


def fetch_and_cache(
    url: str,
    *,
    title: str = "",
    author: str = "",
    content_date: date | None = None,
    newsletter_id: int | None = None,
    source_key: str | None = None,
    content_origin: str = "newsletter",
    content_id: str | None = None,
    tiers: list[str] | None = None,
) -> str:
    """Fetch ``url`` through an ordered tier list, persist, and return content.

    ``source_key`` is the value stored on the row (e.g. ``"super_data_science"``).
    ``content_id`` lets multiple fetch attempts (e.g. YouTube then Whisper for
    a podcast episode) share a single DB row.

    ``tiers`` (subscription-driven): an ordered list of tier names — typically
    ``cfg["fetch_tiers"]`` from the validated subscription config. Each tier
    is tried in order until one returns content. When omitted, falls back to
    URL-category routing (``get_fetch_tiers``) for ad-hoc URLs that don't
    belong to any subscription.
    """
    url = normalize_url(url)
    src_key = source_key or source_key_for_url(url)
    content_id = content_id or store.make_content_id(src_key, url)

    # Check cache — by content_id first, then by URL to catch cross-source duplicates
    # (e.g. a Medium article fetched via fetch_user_content would have content_id
    # "web::<url>" but may already exist as "medium::<url>")
    cached = store.get_content_by_id(content_id)
    if not cached or not cached.content_md:
        cached = store.get_content_by_url(url)
    if cached and cached.content_md:
        logger.info("fetch_and_cache: cache hit for %s", cached.content_id)
        return cached.content_md

    tier_specs = (
        _resolve_named_tiers(tiers) if tiers is not None else get_fetch_tiers(src_key)
    )
    content = ""
    # Pre-initialise loop vars so the persist step below stays defined even if
    # tiers is empty (would only happen on a misconfigured routing key).
    tier_name: str | None = None
    i = -1

    for i, (tier_name, fetcher) in enumerate(tier_specs):
        logger.info("fetch_and_cache: trying tier %s for %s", tier_name, url)
        try:
            result = fetcher(url)
        except Exception as exc:
            logger.warning(
                "fetch_and_cache: tier %s failed for %s: %s",
                tier_name,
                url,
                exc,
            )
            result = FetchResult()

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
            break
        else:
            logger.warning(
                "fetch_and_cache: tier %s returned empty for %s",
                tier_name,
                url,
            )

    scrape_status = "full" if content else "snippet_only"
    successful_tier = tier_name if content else None
    attempts = i + 1  # number of tiers tried

    if not content:
        logger.warning("fetch_and_cache: all tiers failed for %s", url)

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
