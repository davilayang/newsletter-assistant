# knowledge/fetcher/headless_browser.py
# Tier 3: camoufox headless browser — Medium-authenticated fetching.
# Extracted from medium.py.

from __future__ import annotations

import asyncio
import logging
import random

from datetime import datetime
from pathlib import Path

import markdownify as md_lib

from bs4 import BeautifulSoup
from camoufox.async_api import AsyncCamoufox

from .validator import is_valid_content

logger = logging.getLogger(__name__)

AUTH_STATE_PATH = Path("creds/medium_auth.json")
_AUTH_WARN_DAYS = 30

_MAX_RETRIES = 2
_RETRY_BASE_DELAY = 2.0
_INTER_FETCH_DELAY = (1.0, 5.0)


class ScrapingError(RuntimeError):
    """Raised when valid article content could not be retrieved after all retries."""


def check_auth_state(path: Path = AUTH_STATE_PATH) -> None:
    """Log warnings if the auth state file is missing or getting stale."""
    if not path.exists():
        logger.warning(
            "Medium auth state not found at %s — fetching anonymously. "
            "Run scripts/medium_login.py to enable authenticated access.",
            path,
        )
        return

    age_days = (datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)).days
    if age_days > _AUTH_WARN_DAYS:
        logger.warning(
            "Medium auth state is %d days old (threshold: %d days). "
            "Consider re-running scripts/medium_login.py to refresh cookies.",
            age_days,
            _AUTH_WARN_DAYS,
        )


def _html_to_markdown(html: str) -> str:
    """Extract the article body from raw page HTML and convert to markdown."""
    soup = BeautifulSoup(html, "html.parser")
    article = soup.find("article")
    if not article:
        article = soup.find("main") or soup.find("section") or soup.body
    if not article:
        return ""
    for tag in article.find_all(["nav", "footer", "script", "style", "aside"]):
        tag.decompose()
    return md_lib.markdownify(str(article), heading_style="ATX", strip=["img"])


async def _fetch_one(page, url: str) -> str:
    """Fetch a single URL and return markdown, retrying with backoff on bad content."""
    for attempt in range(_MAX_RETRIES + 1):
        if attempt > 0:
            delay = _RETRY_BASE_DELAY * (2 ** (attempt - 1))
            logger.warning(
                "Retry %d/%d for %s (backoff %.1fs)", attempt, _MAX_RETRIES, url, delay
            )
            await asyncio.sleep(delay)

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            try:
                await page.wait_for_selector("article", timeout=10_000)
            except Exception:
                pass

            md = _html_to_markdown(await page.content())
            if is_valid_content(md):
                return md

            logger.warning(
                "Content validation failed for %s (attempt %d/%d): %d chars",
                url,
                attempt + 1,
                _MAX_RETRIES + 1,
                len(md.strip()),
            )
        except Exception as exc:
            logger.warning(
                "Fetch error for %s (attempt %d/%d): %s",
                url,
                attempt + 1,
                _MAX_RETRIES + 1,
                exc,
            )

    raise ScrapingError(
        f"Could not retrieve valid content from {url} after {_MAX_RETRIES + 1} attempts"
    )


async def fetch_articles_async(
    urls: list[str],
    auth_state: Path = AUTH_STATE_PATH,
) -> dict[str, str]:
    """Fetch multiple articles in a single browser session.

    Returns a dict mapping url -> markdown (empty string on failure).
    """
    check_auth_state(auth_state)
    ctx_kwargs: dict = {}
    if auth_state.exists():
        ctx_kwargs["storage_state"] = str(auth_state)

    results: dict[str, str] = {}

    async with AsyncCamoufox(headless=True) as browser:
        context = await browser.new_context(**ctx_kwargs)  # type: ignore[union-attr]
        page = await context.new_page()

        for i, url in enumerate(urls):
            if i > 0:
                delay = random.uniform(*_INTER_FETCH_DELAY)
                logger.debug("Waiting %.1fs before next article", delay)
                await asyncio.sleep(delay)

            try:
                results[url] = await _fetch_one(page, url)
                logger.info("Fetched %s (%d chars)", url, len(results[url]))
            except ScrapingError as exc:
                logger.error("%s", exc)
                results[url] = ""

    return results


def fetch_articles(
    urls: list[str],
    auth_state: Path = AUTH_STATE_PATH,
) -> dict[str, str]:
    """Synchronous wrapper around fetch_articles_async."""
    return asyncio.run(fetch_articles_async(urls, auth_state))
