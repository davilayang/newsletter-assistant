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
from core.registry import load_subscriptions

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
    load_subscriptions().get("medium", {}).get("domains", [])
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


def get_fetch_tiers(src_key: str) -> list[FetchTier]:
    """Return ordered (tier_name, fetch_fn) pairs based on source type.

    YouTube:  youtube_captions (single tier)
    Podcast:  groq_whisper (single tier)
    Medium:   Jina → RapidAPI
    Web:      Jina → Tavily
    """
    if src_key == "youtube":
        return [("youtube_captions", youtube_api.fetch)]

    if src_key == "podcast":
        return [("groq_whisper", podcast.fetch)]

    if src_key == "medium":
        tiers: list[FetchTier] = [("jina", jina.fetch)]
        if settings.rapidapi_key:
            tiers.append(("rapidapi", rapid_api.fetch))
        # TODO: Using jina with cookie forward
        return tiers

    # Generic web
    tiers = [("jina", jina.fetch)]
    if settings.tavily_api_key:
        tiers.append(("tavily", tavily.fetch))
    return tiers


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
    tier_key: str | None = None,
) -> str:
    """Fetch ``url`` through the appropriate tier waterfall and persist the
    result to ``contents``. Returns the fetched markdown, or "" if every tier
    failed.

    ``source_key`` is what gets stored on the row (e.g. ``"super_data_science"``).
    ``tier_key`` overrides the *routing* key when a podcast subscription wants
    to try the ``"youtube"`` tier list against the audio's row, while keeping
    the row's ``source_key`` as the feed's. ``content_id`` lets multiple fetch
    attempts (YouTube then Whisper) share a single DB row.
    """
    url = normalize_url(url)
    src_key = source_key or source_key_for_url(url)
    routing_key = tier_key or src_key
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

    tiers = get_fetch_tiers(routing_key)
    content = ""
    # Pre-initialise loop vars so the persist step below stays defined even if
    # tiers is empty (would only happen on a misconfigured routing key).
    tier_name: str | None = None
    i = -1

    for i, (tier_name, fetcher) in enumerate(tiers):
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
