# knowledge/fetcher/orchestrator.py
# Dispatcher: URL kind → kp fetcher service (almost every kind) OR the one
# remaining NA-local tier (`kp_queue_cache`, a direct read of kp's queue.db
# over a bind mount).
#
# Single entry point: fetch_and_cache(url, *, tiers, ...) → str
#
# All URL kinds NA used to handle locally — article/web, arxiv, youtube,
# medium, pdf, facebook, podcast — now dispatch to kp's standalone fetcher
# service (POST /v1/fetch over the shared `kos-network` Docker network).
# The caller-supplied `tiers` arg is informational for these kinds; a WARN
# is logged when a caller passes a non-default override (useful while
# subscription configs still reference old tier names like "jina").
#
# `kp_queue_cache` is the one local tier left: it's a cross-repo SQLite
# read on kp's queue.db (via the SIBLING_DATA_DIR bind mount), not an
# HTTP fetch — the service doesn't (and shouldn't) own that shortcut.
# The kp_queue subscription handler manually prepends "kp_queue_cache" to
# its tier list; if the cache misses, the URL falls through to service
# dispatch like everything else.

import logging

from collections.abc import Callable
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from core.config import settings
from core.config_loaders import KNOWN_TIERS, TierName, load_subscriptions

from knowledge import store

from . import kp_queue, url_kinds
from .data_models import FetchResult
from .service_client import (
    ServiceFetchFailed,
    ServiceUnreachable,
    _fetch_via_service_sync,
)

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
    if hostname.endswith("arxiv.org") and url_kinds.is_arxiv_url(url):
        try:
            arxiv_id = url_kinds.extract_arxiv_id(url)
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
    if url_kinds.is_youtube_url(url):
        return "youtube"
    if url_kinds.is_audio_url(url):
        return "podcast"
    if url_kinds.is_arxiv_url(url):
        return "arxiv"
    if url_kinds.is_pdf_url(url):
        return "pdf"
    if is_medium_url(url):
        return "medium"
    if url_kinds.is_facebook_url(url):
        return "facebook"
    return "web"


FetchTier = tuple[TierName, Callable[[str], FetchResult]]


# Service-backed URL kinds — i.e. every kind kp's fetcher service knows how
# to handle. NA dispatches these to POST /v1/fetch; kp owns the tier order.
# Podcast was the final cutover (kp Phase 5b); fetches may surface
# ServiceFetchFailed with `retryable=True` during kp's deploy window.
_SERVICE_BACKED_KINDS: frozenset[str] = frozenset(
    {"arxiv", "web", "youtube", "pdf", "medium", "facebook", "podcast"}
)


def tiers_for_url(url: str) -> list[TierName]:
    """Return the (now always-empty) caller tier list for ``url``.

    Every URL kind is service-backed today; the caller-supplied tier list
    is informational only. Kept in the public API so the subscription
    drilldown layer can keep prepending tier names like ``kp_queue_cache``
    to the front of an otherwise-empty list.
    """
    return []


# NA-local tier name → fetcher function. Only `kp_queue_cache` remains
# (cross-repo SQLite read; not a service concern). All other historical
# tier names live in `_SERVICE_TIER_NAMES` below so subscription configs
# that still reference "jina"/"rapidapi"/"groq_whisper" continue to parse;
# they're silently dropped at fetch time with a WARN log.
_LOCAL_TIER_FETCHERS: dict[TierName, Callable[[str], FetchResult]] = {
    "kp_queue_cache": kp_queue.fetch,
}


_SERVICE_TIER_NAMES: frozenset[str] = frozenset(
    {
        "jina",
        "tavily",
        "rapidapi",
        "arxiv",
        "pdf",
        "youtube_captions",
        "facebook_scraper_api4",
        "facebook_scraper3",
        "groq_whisper",
    }
)
assert set(_LOCAL_TIER_FETCHERS.keys()) | _SERVICE_TIER_NAMES == KNOWN_TIERS, (
    f"tier registry drift between core.config_loaders.KNOWN_TIERS "
    f"({sorted(KNOWN_TIERS)}) and orchestrator local + service tier names "
    f"({sorted(set(_LOCAL_TIER_FETCHERS.keys()) | _SERVICE_TIER_NAMES)})"
)


def _is_tier_available(name: str) -> bool:
    """Return False when a tier needs configured state that isn't set."""
    if name == "kp_queue_cache":
        return bool(settings.kp_queue_db_path)
    return True


def _resolve_named_tiers(names: list[TierName]) -> list[FetchTier]:
    """Map caller tier names to (name, fetcher) pairs.

    Service-handled tier names ("jina", "rapidapi", ...) are silently
    dropped with a WARN log — those URLs should already have been routed
    through the service dispatch branch. Unknown tier names raise
    ValueError. Tiers whose backing state is unset are dropped (info log).
    """
    result: list[FetchTier] = []
    for name in names:
        if name in _SERVICE_TIER_NAMES:
            logger.warning(
                "tier %r is service-handled — drop from caller tier list", name
            )
            continue
        fetcher = _LOCAL_TIER_FETCHERS.get(name)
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
    """Fetch ``url``, persist, and return content.

    Dispatch:
      1. ``store`` cache hit → return cached content (no fetch).
      2. ``tiers`` non-empty → run the local cascade first (only useful
         for ``kp_queue_cache`` today; any service-tier names in the list
         are dropped with a WARN). Returns on the first non-empty result.
      3. Otherwise → POST /v1/fetch on kp's fetcher service.

    ``content_id`` lets the caller dictate the persist key — e.g. kp_queue
    uses ``kp_queue::<notion_page_id>`` and needs writes to land on the
    listing stub, not on a derived ``kp_queue::<url>`` sibling row.
    """
    url = normalize_url(url)
    src_key = source_key or source_key_for_url(url)
    if content_id is None:
        content_id = store.make_content_id(src_key, url)

    cached = store.get_content_by_id(content_id)
    if not cached or not cached.content_md:
        cached = store.get_content_by_url(url)
    if cached and cached.content_md:
        logger.info("fetch_and_cache: cache hit for %s", cached.content_id)
        store.touch_content(cached.content_id)
        return cached.content_md

    # Try local tiers first (today: only kp_queue_cache, when the subscription
    # handler prepends it). Service-tier names in `tiers` are dropped here.
    local_specs = _resolve_named_tiers(tiers)
    for i, (tier_name, fetcher) in enumerate(local_specs):
        logger.info("fetch_and_cache: trying local tier %s for %s", tier_name, url)
        try:
            result = fetcher(url)
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"[:300]
            logger.error(
                "fetch_and_cache: local tier %s raised for %s — %s",
                tier_name,
                url,
                reason,
                exc_info=True,
            )
            continue
        if result.content:
            logger.info(
                "fetch_and_cache: local tier %s success for %s (%d chars)",
                tier_name,
                url,
                len(result.content),
            )
            _persist(
                content=result.content,
                content_id=content_id,
                src_key=src_key,
                title=title or result.title,
                author=author or result.author,
                content_date=content_date or result.content_date,
                url=url,
                fetch_tier=tier_name,
                fetch_attempts=i + 1,
                newsletter_id=newsletter_id,
                content_origin=content_origin,
            )
            return result.content

    # Fall through to the service.
    return _fetch_via_service_and_persist(
        url=url,
        kind=src_key,
        content_id=content_id,
        src_key=src_key,
        title=title,
        author=author,
        content_date=content_date,
        newsletter_id=newsletter_id,
        content_origin=content_origin,
        prior_attempts=len(local_specs),
    )


def _fetch_via_service_and_persist(
    *,
    url: str,
    kind: str,
    content_id: str,
    src_key: str,
    title: str,
    author: str,
    content_date: date | None,
    newsletter_id: int | None,
    content_origin: str,
    prior_attempts: int = 0,
) -> str:
    logger.info("fetch_and_cache: dispatching %s (%s) via fetcher service", url, kind)
    content = ""
    successful_tier: str | None = None
    try:
        result = _fetch_via_service_sync(url=url, kind=kind)
        content = result.content
        successful_tier = result.fetch_tier or None
        if not title and result.title:
            title = result.title
        if not author and result.author:
            author = result.author
        if content_date is None and result.content_date:
            content_date = result.content_date
        if content:
            logger.info(
                "fetch_and_cache: service returned %d chars (tier=%s) for %s",
                len(content),
                successful_tier,
                url,
            )
        else:
            logger.warning(
                "fetch_and_cache: service returned empty content for %s", url
            )
    except ServiceUnreachable as exc:
        logger.error("fetch_and_cache: service unreachable for %s (%s)", url, exc)
    except ServiceFetchFailed as exc:
        logger.warning(
            "fetch_and_cache: service returned %s (retryable=%s) for %s",
            exc.status,
            exc.retryable,
            url,
        )

    _persist(
        content=content,
        content_id=content_id,
        src_key=src_key,
        title=title,
        author=author,
        content_date=content_date,
        url=url,
        fetch_tier=successful_tier,
        fetch_attempts=prior_attempts + 1,
        newsletter_id=newsletter_id,
        content_origin=content_origin,
    )
    return content


def _persist(
    *,
    content: str,
    content_id: str,
    src_key: str,
    title: str,
    author: str,
    content_date: date | None,
    url: str,
    fetch_tier: str | None,
    fetch_attempts: int,
    newsletter_id: int | None,
    content_origin: str,
) -> None:
    store.upsert_content_result(
        content_id=content_id,
        source_key=src_key,
        content_date=content_date,
        title=title,
        content_md=content,
        author=author,
        url=url,
        scrape_status="full" if content else "snippet_only",
        fetch_tier=fetch_tier,
        fetch_attempts=fetch_attempts,
        newsletter_id=newsletter_id,
        content_origin=content_origin,
    )
