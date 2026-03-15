# knowledge/fetcher/orchestrator.py
# Waterfall fetch logic: Jina → RapidAPI → headless browser (camoufox).

from __future__ import annotations

import logging
import time

from datetime import date

from core.config import settings

from knowledge import store

from . import headless_browser, jina, rapid_api

logger = logging.getLogger(__name__)

_CAMOUFOX_BATCH_SIZE = 3
_JINA_INTER_REQUEST_DELAY = 5.0


def fetch_articles(urls: list[str]) -> dict[str, str]:
    """Tiered fetch for a batch of URLs. Returns url -> markdown.

    Tries tiers in order: Jina Reader -> RapidAPI -> headless browser.
    Empty string is returned for any URL where all tiers fail.
    """
    results: dict[str, str] = {}
    tier2_needed: list[str] = []

    # Tier 1: Jina
    needs_jina_delay = not settings.jina_api_key
    for i, url in enumerate(urls):
        if needs_jina_delay and i > 0:
            logger.debug("Jina inter-request delay %.1fs", _JINA_INTER_REQUEST_DELAY)
            time.sleep(_JINA_INTER_REQUEST_DELAY)
        content = jina.fetch(url)
        if content:
            logger.info("Tier 1 (Jina) success: %s (%d chars)", url, len(content))
            results[url] = content
        else:
            tier2_needed.append(url)

    # Tier 2: RapidAPI (mediumapi.com)
    tier3_needed: list[str] = []
    for url in tier2_needed:
        content = rapid_api.fetch(url)
        if content:
            logger.info("Tier 2 (RapidAPI) success: %s (%d chars)", url, len(content))
            results[url] = content
        else:
            tier3_needed.append(url)

    # Tier 3: headless browser (camoufox) in batches
    if tier3_needed:
        logger.info("Tier 3 (headless browser): %d URL(s) remaining", len(tier3_needed))
        for i in range(0, len(tier3_needed), _CAMOUFOX_BATCH_SIZE):
            batch = tier3_needed[i : i + _CAMOUFOX_BATCH_SIZE]
            logger.info("headless browser: fetching batch of %d URL(s)", len(batch))
            batch_results = headless_browser.fetch_articles(batch)
            results.update(batch_results)

    return results


def fetch_and_cache(
    url: str,
    title: str = "",
    author: str = "",
    newsletter_date: date | None = None,
    newsletter_id: int | None = None,
    source_key: str = "medium",
) -> str:
    """Fetch one article, persist to store, return markdown.

    Used by the agent's read_user_article tool so live fetches are not thrown away.
    Returns empty string if all tiers fail.
    """
    content_map = fetch_articles([url])
    content = content_map.get(url, "")

    if content:
        scrape_status = "full"
    else:
        logger.warning("All tiers failed for %s — content unavailable", url)
        scrape_status = "snippet_only"

    content_id = store.make_content_id(source_key, url)

    # Ensure we have a newsletter_id to satisfy the FK constraint
    if newsletter_id is None:
        # Try to find existing content row for the newsletter_id
        existing = store.get_content_by_id(content_id)
        if existing:
            newsletter_id = existing.newsletter_id
        else:
            # Create a placeholder newsletter record
            newsletter_id = store.upsert_newsletter(
                source_key=source_key,
                newsletter_date=newsletter_date,
                subject=f"{source_key} - {newsletter_date.isoformat() if newsletter_date else 'unknown'}",
                content_md="",
            )

    store.upsert_content(
        content_id=content_id,
        newsletter_id=newsletter_id,
        source_key=source_key,
        content_date=newsletter_date,
        title=title,
        content_md=content,
        author=author,
        url=url,
        scrape_status=scrape_status,
    )

    return content
