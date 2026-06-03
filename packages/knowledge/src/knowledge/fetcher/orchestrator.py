# knowledge/fetcher/orchestrator.py
# Waterfall fetch logic for article/media content.
#
# Single entry point: fetch_and_cache(url, *, tiers, ...) → str
# Tier order is the caller's responsibility — both subscription and ad-hoc
# callers derive it from `tiers_for_url(url)`.

import logging

from collections.abc import Callable
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from core.config import settings
from core.config_loaders import KNOWN_TIERS, TierName, load_subscriptions

from knowledge import store

from . import (
    arxiv_fetcher,
    facebook_scraper3,
    facebook_scraper_api4,
    jina,
    kp_queue,
    pdf_fetcher,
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


def is_pdf_url(url: str) -> bool:
    """True if the URL path ends with ``.pdf`` (case-insensitive)."""
    try:
        path = (urlparse(url).path or "").lower()
    except Exception:
        return False
    return path.endswith(".pdf")


def normalize_url(url: str) -> str:
    """Strip query parameters and fragments from a URL.

    YouTube URLs keep the ``v`` param since it identifies the video.

    Cross-repo contract: knowledge-pipeline's ``canonicalize_url``
    (``packages/orchestrators/src/orchestrators/defs/triage_queued_items/classify.py``)
    MUST produce the same string for every input shape kp ingests. Drift
    breaks the ``kp_queue_cache`` tier's exact-match SQL lookup on
    ``queue_items.canonical_url`` — silent miss + slow fallback fetch
    (observed in prod 2026-06-03; see live-session review at session
    ``pr-review-6d785a0d``). When changing this function, update kp's
    ``canonicalize_url`` in lockstep AND backfill ``queue_items.canonical_url``.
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
    if is_pdf_url(url):
        return "pdf"
    if is_medium_url(url):
        return "medium"
    if facebook_scraper_api4.is_facebook_url(url):
        return "facebook"
    return "web"


FetchTier = tuple[TierName, Callable[[str], FetchResult]]


# URL kind → ordered tier list. Single source of truth for "what tiers handle
# this URL kind" — consulted by both ad-hoc callers (fetch_user_content) and
# the subscription drilldown path (fetch_subscription_item). "web" is the
# catch-all for URLs with no specialised handler.
_TIERS_BY_URL_KIND: dict[str, list[TierName]] = {
    "youtube": ["youtube_captions"],
    "podcast": ["groq_whisper"],
    "medium": ["jina", "rapidapi"],
    "arxiv": ["arxiv", "jina"],
    "pdf": ["pdf"],
    "facebook": ["facebook_scraper_api4", "facebook_scraper3"],
    "web": ["jina", "tavily"],
}


def tiers_for_url(url: str) -> list[TierName]:
    """Return the ordered tier list for ``url`` based on its URL kind.

    `_TIERS_BY_URL_KIND` is the single source of truth — there is no
    per-caller override. Always returns a fresh list so callers may mutate.
    """
    kind = source_key_for_url(normalize_url(url))
    return list(_TIERS_BY_URL_KIND[kind])


# Tier name → fetcher function. `_TIERS_BY_URL_KIND` (above) and ad-hoc
# callers reference tiers by these names; the orchestrator looks them up
# here at fetch time. The set of valid tier names lives in
# core.config_loaders.KNOWN_TIERS; the assert below catches drift between
# the two at startup.
_TIER_FETCHERS: dict[TierName, Callable[[str], FetchResult]] = {
    "youtube_captions": youtube_api.fetch,
    "groq_whisper": podcast.fetch,
    "jina": jina.fetch,
    "rapidapi": rapid_api.fetch,
    "tavily": tavily.fetch,
    "arxiv": arxiv_fetcher.fetch,
    "pdf": pdf_fetcher.fetch,
    "facebook_scraper_api4": facebook_scraper_api4.fetch,
    "facebook_scraper3": facebook_scraper3.fetch,
    "kp_queue_cache": kp_queue.fetch,
}

# Drift check — fail loudly at module load if KNOWN_TIERS and _TIER_FETCHERS
# disagree. Adding/removing a tier must touch both in the same commit.
assert set(_TIER_FETCHERS.keys()) == KNOWN_TIERS, (
    f"tier registry drift between core.config_loaders.KNOWN_TIERS "
    f"({sorted(KNOWN_TIERS)}) and orchestrator._TIER_FETCHERS "
    f"({sorted(_TIER_FETCHERS.keys())})"
)


def _is_tier_available(name: str) -> bool:
    """Return False when a tier needs configured state that isn't set.

    Path-backed tiers (``kp_queue_cache``) check ``settings`` for the path
    string; existence of the file is validated by pydantic at boot
    (``Settings._validate_sibling_data_dir``) so a non-empty value is
    sufficient here — no per-request stat call.
    """
    if name in ("rapidapi", "facebook_scraper_api4", "facebook_scraper3"):
        return bool(settings.rapidapi_key)
    if name == "tavily":
        return bool(settings.tavily_api_key)
    if name == "kp_queue_cache":
        return bool(settings.kp_queue_db_path)
    return True


def _resolve_named_tiers(names: list[TierName]) -> list[FetchTier]:
    """Map tier names to (name, fetcher) pairs, raising on unknown names and
    dropping tiers whose API key isn't configured.

    Unknown names are caught at YAML load via core.config_loaders's validator; this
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
    content_id: str | None = None,
) -> str:
    """Fetch ``url`` through an ordered tier list, persist, and return content.

    ``tiers`` is required — every caller passes its tier list explicitly
    (normally derived from ``tiers_for_url(url)``).

    ``source_key`` is the value stored on the row (e.g. ``"super_data_science"``).

    ``content_id`` lets the caller dictate the persist key — e.g. kp_queue uses
    ``kp_queue::<notion_page_id>`` and needs writes to land on the listing stub,
    not on a derived ``kp_queue::<url>`` sibling row. When omitted, derived from
    ``source_key`` + ``url`` (the original URL-keyed behaviour).
    """
    url = normalize_url(url)
    src_key = source_key or source_key_for_url(url)
    if content_id is None:
        content_id = store.make_content_id(src_key, url)

    # Check cache — by content_id first, then by URL to catch cross-source duplicates
    # (e.g. a Medium article fetched via fetch_user_content would have content_id
    # "web::<url>" but may already exist as "medium::<url>")
    cached = store.get_content_by_id(content_id)
    by_url_fallback = False
    if not cached or not cached.content_md:
        cached = store.get_content_by_url(url)
        by_url_fallback = cached is not None
    if cached and cached.content_md:
        logger.info("fetch_and_cache: cache hit for %s", cached.content_id)
        store.touch_content(cached.content_id)
        # Backfill: if the caller's content_id row exists but is empty and the
        # URL fallback found the content under a sibling row, copy the content
        # onto the caller's row so subsequent drilldowns hit by-id (e.g. kp_queue
        # migrating from URL-embedded to notion_page_id-keyed content_ids).
        if by_url_fallback and cached.content_id != content_id:
            store.upsert_content_result(
                content_id=content_id,
                content_md=cached.content_md,
                source_key=src_key,
                content_origin=content_origin,
                url=url,
                title=cached.title or title,
                author=cached.author or author,
                content_date=cached.content_date or content_date,
                newsletter_id=cached.newsletter_id or newsletter_id,
                fetch_tier=cached.fetch_tier or "",
                scrape_status=cached.scrape_status or "full",
            )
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
        if content_date is None and result.content_date:
            content_date = result.content_date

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
