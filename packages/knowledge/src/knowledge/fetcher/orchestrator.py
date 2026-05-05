# knowledge/fetcher/orchestrator.py
# Waterfall fetch logic for article/media content.
#
# Single entry point: fetch_and_cache(url, ...) → str
# Source-aware tier routing is built-in (Medium vs generic URLs).

import logging

from collections.abc import Callable
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import yaml

from core.config import settings

from knowledge import store

from . import jina, podcast, rapid_api, tavily, youtube_api
from .data_models import FetchResult

logger = logging.getLogger(__name__)

_SUBSCRIPTIONS_PATH = settings.paths.subscriptions_yaml


# ---------------------------------------------------------------------------
# Source-aware routing
# ---------------------------------------------------------------------------


# TODO: Should use the configs.py Path top retrieve?
def _load_medium_domains() -> set[str]:
    """Load Medium platform domains from subscriptions.yaml."""
    with _SUBSCRIPTIONS_PATH.open() as f:
        data = yaml.safe_load(f)
    return set(data.get("medium", {}).get("domains", []))


_MEDIUM_DOMAINS = _load_medium_domains()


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
    secondary_url: str | None = None,
    tier_key: str | None = None,
) -> str:
    """Fetch any URL using source-aware tiers, persist to store, return markdown.

    Determines the fetch tier order based on URL (Medium vs generic).
    Returns empty string if all tiers fail.

    ``content_id`` may be provided to override the auto-derived ID, which lets
    multiple fetch attempts (e.g. YouTube then Whisper) share a single DB row.
    ``secondary_url`` is stored alongside the primary URL (e.g. the audio URL
    when YouTube captions succeed, or the YouTube URL when Whisper is used).
    ``tier_key`` decouples fetch-tier selection from the stored ``source_key``;
    when omitted, the stored ``source_key`` is also used for routing (legacy
    behaviour). Used by ``fetch_episode_and_cache`` so a podcast row keeps its
    feed source_key (e.g. ``"super_data_science"``) while routing through the
    ``"youtube"`` or ``"podcast"`` tier list.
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
        secondary_url=secondary_url,
        scrape_status=scrape_status,
        fetch_tier=successful_tier,
        fetch_attempts=attempts,
        newsletter_id=newsletter_id,
        content_origin=content_origin,
    )

    return content


# ---------------------------------------------------------------------------
# Episode fetch helper (podcast RSS sources)
# ---------------------------------------------------------------------------


def fetch_episode_and_cache(
    audio_url: str,
    *,
    youtube_url: str | None = None,
    title: str = "",
    author: str = "",
    content_date: date | None = None,
    newsletter_id: int | None = None,
    source_key: str,
) -> str:
    """Fetch a podcast episode, preferring YouTube captions over Whisper.

    The content row is always keyed by ``audio_url`` regardless of which tier
    succeeds, so YouTube and Whisper attempts share a single DB row.

    Fetch strategy:
    1. If ``youtube_url`` is provided, attempt ``youtube_captions`` tier first.
       On success, store ``audio_url`` as ``secondary_url`` (so the row knows
       the canonical audio source even when the transcript came from YouTube).
    2. If YouTube is absent or returns empty, fall back to ``groq_whisper`` on
       ``audio_url``.  ``secondary_url`` is set to ``youtube_url`` (when present)
       so the row records that a YouTube link exists but wasn't usable.

    Args:
        audio_url: Direct audio enclosure URL from the RSS feed.
        youtube_url: Optional YouTube link found in the episode show notes.
        title: Episode title for metadata.
        author: Episode author / podcast name.
        content_date: Episode publish date.
        newsletter_id: Parent newsletter row ID (if already written).
        source_key: Source identifier, e.g. ``"super_data_science"``.

    Returns:
        Transcript/captions markdown, or empty string if all tiers fail.
    """
    # Pin a single content_id derived from the canonical audio URL so that
    # YouTube and Whisper calls update the same DB row.
    pinned_id = store.make_content_id(source_key, audio_url)

    if youtube_url:
        result = fetch_and_cache(
            youtube_url,
            source_key=source_key,
            tier_key="youtube",
            content_origin="podcast",
            content_id=pinned_id,
            secondary_url=audio_url,
            title=title,
            author=author,
            content_date=content_date,
            newsletter_id=newsletter_id,
        )
        if result:
            return result

    # YouTube unavailable or returned empty — fall back to Whisper on audio.
    return fetch_and_cache(
        audio_url,
        source_key=source_key,
        tier_key="podcast",
        content_origin="podcast",
        content_id=pinned_id,
        secondary_url=youtube_url,
        title=title,
        author=author,
        content_date=content_date,
        newsletter_id=newsletter_id,
    )
