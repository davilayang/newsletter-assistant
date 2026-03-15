# knowledge/fetcher/orchestrator.py
# Waterfall fetch logic for article content.
#
# Two fetch paths:
#   fetch_and_cache_medium  — Medium-specific tiers: Jina → RapidAPI → headless browser
#   fetch_and_cache_generic — Source-aware tiers via routing.get_fetch_tiers()

from __future__ import annotations

import logging

from collections.abc import Callable
from datetime import date

from knowledge import store

from . import headless_browser, jina, rapid_api
from .routing import get_fetch_tiers, source_key_for_url

logger = logging.getLogger(__name__)


def fetch_medium_article(url: str) -> str:
    """Tiered fetch for a single Medium URL. Returns markdown or empty string.

    Tries tiers in order: Jina Reader -> RapidAPI -> headless browser.
    """
    # Tier 1: Jina
    content = jina.fetch(url)
    if content:
        logger.info("Tier 1 (Jina) success: %s (%d chars)", url, len(content))
        return content

    # Tier 2: RapidAPI (mediumapi.com)
    content = rapid_api.fetch(url)
    if content:
        logger.info("Tier 2 (RapidAPI) success: %s (%d chars)", url, len(content))
        return content

    # Tier 3: headless browser (camoufox)
    # NOTE: Not working
    logger.info("Tier 3 (headless browser): fetching %s", url)
    batch_results = headless_browser.fetch_articles([url])
    content = batch_results.get(url, "")
    if content:
        logger.info(
            "Tier 3 (headless browser) success: %s (%d chars)", url, len(content)
        )
    return content


def fetch_and_cache_medium(
    url: str,
    title: str = "",
    author: str = "",
    newsletter_date: date | None = None,
    newsletter_id: int | None = None,
    source_key: str = "medium",
) -> str:
    """Fetch one Medium article, persist to store, return markdown.

    Used by the agent's fetch_listing_article tool so fetches are not thrown away.
    Returns empty string if all tiers fail.
    """
    content = fetch_medium_article(url)

    if content:
        scrape_status = "full"
    else:
        logger.warning("All tiers failed for %s — content unavailable", url)
        scrape_status = "snippet_only"

    content_id = store.make_content_id(source_key, url)

    store.upsert_content(
        content_id=content_id,
        source_key=source_key,
        content_date=newsletter_date,
        title=title,
        content_md=content,
        author=author,
        url=url,
        scrape_status=scrape_status,
        newsletter_id=newsletter_id,
    )

    return content


def fetch_and_cache_generic(
    url: str,
    on_tier_failed: Callable[[str], None] | None = None,
) -> str:
    """Fetch any URL using source-aware tiers, persist to store, return markdown.

    Uses routing.get_fetch_tiers() to determine the tier order based on the URL.
    Calls on_tier_failed(tier_name) between tiers so callers can provide UX updates.
    Returns empty string if all tiers fail.
    """
    src_key = source_key_for_url(url)
    content_id = store.make_content_id(src_key, url)

    # Check cache first
    cached = store.get_content_by_id(content_id)
    if cached and cached.content_md:
        logger.info("fetch_and_cache_generic: cache hit for %s", content_id)
        return cached.content_md

    tiers = get_fetch_tiers(url)
    content = ""

    for i, (tier_name, fetcher) in enumerate(tiers):
        logger.info("fetch_and_cache_generic: trying tier %s for %s", tier_name, url)
        try:
            content = fetcher(url)
        except Exception as exc:
            logger.warning(
                "fetch_and_cache_generic: tier %s failed for %s: %s",
                tier_name,
                url,
                exc,
            )
            content = ""

        if content:
            logger.info(
                "fetch_and_cache_generic: tier %s success for %s (%d chars)",
                tier_name,
                url,
                len(content),
            )
            break

        # Notify caller before next tier (skip on last)
        if on_tier_failed and i < len(tiers) - 1:
            on_tier_failed(tier_name)

    if not content:
        logger.warning("fetch_and_cache_generic: all tiers failed for %s", url)
        return ""

    # Persist to store
    store.upsert_content(
        content_id=content_id,
        source_key=src_key,
        content_date=None,
        title="",
        content_md=content,
        author="",
        url=url,
        scrape_status="full",
        content_origin="user",
    )

    return content
