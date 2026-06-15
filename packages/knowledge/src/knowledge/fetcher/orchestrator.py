# knowledge/fetcher/orchestrator.py
# Dispatcher: URL kind → (kp fetcher service | NA-local tier cascade).
#
# Single entry point: fetch_and_cache(url, *, tiers, ...) → str
#
# For service-backed kinds (arxiv, web, youtube, pdf, medium), NA POSTs to
# kp's standalone fetcher service over the shared `kos-network` Docker
# network and the local `tiers` arg is ignored (a WARN is logged when a
# caller passes a non-default override — useful while subscription configs
# still reference the old tier names).
#
# For NA-local kinds (podcast, facebook, kp_queue_cache), NA cascades through
# its own fetcher modules as before. The cascade lives here because each of
# those kinds has NA-specific concerns the service doesn't (yet) own:
# Whisper transcription cost, Facebook image extraction, cross-repo SQLite
# direct-read.

import logging

from collections.abc import Callable
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from core.config import settings
from core.config_loaders import KNOWN_TIERS, TierName, load_subscriptions

from knowledge import store

from . import (
    arxiv_fetcher,
    facebook_scraper_api4,
    kp_queue,
    podcast,
    youtube_api,
)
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


# Service-backed URL kinds. NA dispatches these to kp's fetcher service
# (POST /v1/fetch) instead of running its own tier cascade. The mapping of
# kind → tier order lives server-side in kp's handlers.
_SERVICE_BACKED_KINDS: frozenset[str] = frozenset(
    {"arxiv", "web", "youtube", "pdf", "medium", "facebook"}
)


# NA-local URL kinds → ordered tier list. Used only for kinds NOT in
# `_SERVICE_BACKED_KINDS`: podcast (Whisper cost owned by NA until kp
# Phase 5b), kp_queue (cross-repo SQLite direct read).
_TIERS_BY_URL_KIND: dict[str, list[TierName]] = {
    "podcast": ["groq_whisper"],
}


def tiers_for_url(url: str) -> list[TierName]:
    """Return the ordered tier list for ``url``.

    For service-backed kinds, returns an empty list — the orchestrator
    short-circuits to the service and ignores any caller-supplied tier
    override. For NA-local kinds, returns the registered list (always a
    fresh copy so callers may mutate).
    """
    kind = source_key_for_url(normalize_url(url))
    if kind in _SERVICE_BACKED_KINDS:
        return []
    return list(_TIERS_BY_URL_KIND.get(kind, []))


# NA-local tier name → fetcher function. Service-backed kinds are handled
# by the dispatch branch in `fetch_and_cache` and do NOT appear here.
# The cross-check against `KNOWN_TIERS` below catches drift between this
# registry and the tier-name vocabulary in `core.config_loaders` (the
# vocabulary still includes service-backed names so subscription configs
# referencing them parse cleanly during the cutover; the soft override
# guard in `fetch_and_cache` then logs a WARN at fetch time).
_LOCAL_TIER_FETCHERS: dict[TierName, Callable[[str], FetchResult]] = {
    "groq_whisper": podcast.fetch,
    "kp_queue_cache": kp_queue.fetch,
}


# Tier-name vocabulary cross-check. Service-backed tier names still live in
# `KNOWN_TIERS` so old subscription configs referencing them parse cleanly;
# they are intentionally absent from `_LOCAL_TIER_FETCHERS`. This assertion
# verifies that every locally-implemented tier is recognised by the config
# loader (catches typos and stale entries), but tolerates names that exist
# only as service-handled placeholders.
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
    """Map tier names to (name, fetcher) pairs.

    Unknown tier names raise ValueError. Tier names that reference
    service-handled fetchers (jina/tavily/rapidapi/...) are silently
    dropped here — those URLs should already have been routed through
    the service dispatch branch by the caller. Tiers whose API key is
    unset are also dropped (with an info log).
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

    For service-backed kinds (arxiv, web, youtube, pdf, medium), the
    ``tiers`` argument is informational — the orchestrator dispatches to
    kp's fetcher service which owns the cascade. Passing a non-empty
    ``tiers`` for a service-backed kind logs a WARN and is otherwise
    ignored. This soft guard exists so subscription configs referencing
    old tier names ("jina", "rapidapi", ...) don't break during cutover.

    For NA-local kinds (podcast, facebook), ``tiers`` is the cascade order.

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

    if src_key in _SERVICE_BACKED_KINDS:
        if tiers:
            logger.warning(
                "fetch_and_cache: ignoring caller tiers=%s for service-backed "
                "kind %r (%s)",
                tiers,
                src_key,
                url,
            )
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
        )

    return _fetch_via_local_cascade_and_persist(
        url=url,
        tiers=tiers,
        content_id=content_id,
        src_key=src_key,
        title=title,
        author=author,
        content_date=content_date,
        newsletter_id=newsletter_id,
        content_origin=content_origin,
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
) -> str:
    logger.info("fetch_and_cache: dispatching %s (%s) via fetcher service", url, kind)
    content = ""
    successful_tier: str | None = None
    error_reason = ""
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
            error_reason = "service returned empty content"
            logger.warning("fetch_and_cache: %s for %s", error_reason, url)
    except ServiceUnreachable as exc:
        error_reason = f"service unreachable: {exc}"[:300]
        logger.error("fetch_and_cache: %s (%s)", error_reason, url)
    except ServiceFetchFailed as exc:
        error_reason = f"service returned {exc.status} (retryable={exc.retryable})"
        logger.warning("fetch_and_cache: %s for %s", error_reason, url)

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
        fetch_tier=successful_tier,
        fetch_attempts=1,
        newsletter_id=newsletter_id,
        content_origin=content_origin,
    )
    return content


def _fetch_via_local_cascade_and_persist(
    *,
    url: str,
    tiers: list[str],
    content_id: str,
    src_key: str,
    title: str,
    author: str,
    content_date: date | None,
    newsletter_id: int | None,
    content_origin: str,
) -> str:
    tier_specs = _resolve_named_tiers(tiers)
    content = ""
    tier_name: str | None = None
    i = -1
    tier_errors: dict[str, str] = {}

    for i, (tier_name, fetcher) in enumerate(tier_specs):
        logger.info("fetch_and_cache: trying tier %s for %s", tier_name, url)
        try:
            result = fetcher(url)
        except Exception as exc:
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
    attempts = i + 1

    if not content:
        summary = (
            ", ".join(f"{t}={r}" for t, r in tier_errors.items()) or "no tiers ran"
        )
        logger.warning("fetch_and_cache: all tiers failed for %s — %s", url, summary)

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
