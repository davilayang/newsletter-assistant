# knowledge/fetcher/orchestrator.py
# Waterfall fetch logic for article content.
#
# Single entry point: fetch_and_cache(url, ...) → str
# Source-aware tier routing is built-in (Medium vs generic URLs).

import logging

from collections.abc import Callable
from datetime import date
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import yaml

from core.config import settings

from knowledge import podcast, store

from . import jina, rapid_api, tavily

logger = logging.getLogger(__name__)

_NEWSLETTERS_PATH = Path(__file__).parents[5] / "config" / "newsletters.yaml"


# ---------------------------------------------------------------------------
# Source-aware routing
# ---------------------------------------------------------------------------


def _load_medium_domains() -> set[str]:
    """Load Medium platform domains from newsletters.yaml."""
    with _NEWSLETTERS_PATH.open() as f:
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

    # YouTube: preserve the video ID query parameter
    if hostname in ("youtube.com", "m.youtube.com"):
        from urllib.parse import parse_qs, urlencode

        v = parse_qs(parsed.query).get("v", [""])[0]
        query = urlencode({"v": v}) if v else ""
        return urlunparse(parsed._replace(query=query, fragment="")).rstrip("/")

    return urlunparse(parsed._replace(query="", fragment="")).rstrip("/")


def source_key_for_url(url: str) -> str:
    """Derive a source_key from a URL for storage purposes."""
    if podcast.is_youtube_url(url):
        return "youtube"
    if podcast.is_audio_url(url):
        return "podcast"
    if is_medium_url(url):
        return "medium"
    return "web"


FetchTier = tuple[str, Callable[[str], str]]


def get_fetch_tiers(url: str) -> list[FetchTier]:
    """Return ordered (tier_name, fetch_fn) pairs for a URL.

    Medium URLs: Jina → RapidAPI
    Other URLs:  Jina → Tavily
    """
    if is_medium_url(url):
        tiers: list[FetchTier] = [("jina", jina.fetch)]
        if settings.rapidapi_key:
            tiers.append(("rapidapi", rapid_api.fetch))
        # TODO: Using jina with cookie forward
        return tiers

    # Generic Flow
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
    on_tier_failed: Callable[[str], None] | None = None,
) -> str:
    """Fetch any URL using source-aware tiers, persist to store, return markdown.

    Determines the fetch tier order based on URL (Medium vs generic).
    Calls on_tier_failed(tier_name) between tiers so callers can provide UX updates.
    Returns empty string if all tiers fail.
    """
    url = normalize_url(url)
    src_key = source_key or source_key_for_url(url)
    content_id = store.make_content_id(src_key, url)

    # Check cache — by content_id first, then by URL to catch cross-source duplicates
    # (e.g. a Medium article fetched via read_user_article would have content_id
    # "web::<url>" but may already exist as "medium::<url>")
    cached = store.get_content_by_id(content_id)
    if not cached or not cached.content_md:
        cached = store.get_content_by_url(url)
    if cached and cached.content_md:
        logger.info("fetch_and_cache: cache hit for %s", cached.content_id)
        return cached.content_md

    # YouTube — pull existing transcript (free, no API key needed)
    if src_key == "youtube":
        content = podcast.fetch_youtube_transcript(url)
        scrape_status = "full" if content else "snippet_only"
        store.upsert_content_result(
            content_id=content_id,
            source_key=src_key,
            content_date=content_date,
            title=title,
            content_md=content,
            author=author,
            url=url,
            scrape_status=scrape_status,
            fetch_tier="youtube_captions",
            fetch_attempts=1,
            newsletter_id=newsletter_id,
            content_origin=content_origin,
        )
        return content

    # Audio URLs bypass tier routing — download and transcribe directly
    if src_key == "podcast":
        audio_path = podcast.download_audio(url)
        try:
            content = podcast.transcribe(audio_path)
        finally:
            audio_path.unlink(missing_ok=True)

        scrape_status = "full" if content else "snippet_only"
        store.upsert_content_result(
            content_id=content_id,
            source_key=src_key,
            content_date=content_date,
            title=title,
            content_md=content,
            author=author,
            url=url,
            scrape_status=scrape_status,
            fetch_tier="groq_whisper",
            fetch_attempts=1,
            newsletter_id=newsletter_id,
            content_origin=content_origin,
        )
        return content

    tiers = get_fetch_tiers(url)
    content = ""

    for i, (tier_name, fetcher) in enumerate(tiers):
        logger.info("fetch_and_cache: trying tier %s for %s", tier_name, url)
        try:
            content = fetcher(url)
        except Exception as exc:
            logger.warning(
                "fetch_and_cache: tier %s failed for %s: %s",
                tier_name,
                url,
                exc,
            )
            content = ""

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

        # Notify caller before next tier (skip on last)
        if on_tier_failed and i < len(tiers) - 1:
            on_tier_failed(tier_name)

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
