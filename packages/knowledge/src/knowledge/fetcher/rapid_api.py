# knowledge/fetcher/rapid_api.py
# Tier 2: mediumapi.com via RapidAPI — handles Medium paywall.

import logging
import re

from datetime import date, datetime, timezone

import httpx

from core.config import settings

from .data_models import FetchResult
from .validator import is_valid_content

logger = logging.getLogger(__name__)

_MEDIUMAPI_URL = "https://medium2.p.rapidapi.com/article/{article_id}/markdown"


def _extract_medium_author(data: dict) -> str:
    """mediumapi.com returns author as either a string or a {name: ...} object."""
    author = data.get("author")
    if isinstance(author, dict):
        return author.get("name", "") or author.get("username", "")
    if isinstance(author, str):
        return author
    return ""


def _parse_medium_date(value: str | int | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, int):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).date()
        except (OSError, OverflowError, ValueError):
            return None
    try:
        return datetime.fromisoformat(
            str(value).rstrip("Z").replace("Z", "+00:00")
        ).date()
    except ValueError:
        return None


def _medium_article_id(url: str) -> str | None:
    """Extract the hex article ID from a Medium URL (8-12 hex chars at the end)."""
    clean = url.rstrip("/").split("?")[0]
    m = re.search(r"-([a-f0-9]{8,12})$", clean)
    return m.group(1) if m else None


def fetch(url: str) -> FetchResult:
    """Fetch article via mediumapi.com (RapidAPI). Returns FetchResult with markdown."""
    if not settings.rapidapi_key:
        raise ValueError("RAPIDAPI_KEY is not configured")

    article_id = _medium_article_id(url)
    if article_id is None:
        logger.debug("Cannot extract article ID from %s — skipping Tier 2", url)
        return FetchResult(error="non-Medium URL (no article ID)")

    endpoint = _MEDIUMAPI_URL.format(article_id=article_id)
    headers = {
        "X-RapidAPI-Key": settings.rapidapi_key,
        "X-RapidAPI-Host": "medium2.p.rapidapi.com",
    }

    try:
        resp = httpx.get(endpoint, headers=headers, timeout=20)

        remaining = int(resp.headers.get("x-ratelimit-requests-remaining", 99))
        if remaining <= 10:
            logger.warning(
                "RapidAPI quota low: %d requests remaining this month", remaining
            )
        if remaining == 0:
            logger.warning("RapidAPI quota exhausted — skipping Tier 2 for %s", url)
            return FetchResult(error="quota exhausted")

        if resp.status_code == 429:
            logger.warning("mediumapi rate-limited (429) for %s — skipping tier", url)
            return FetchResult(error="HTTP 429 (rate limited)")
        if resp.status_code >= 400:
            logger.warning(
                "mediumapi HTTP %d for %s — skipping tier", resp.status_code, url
            )
            return FetchResult(error=f"HTTP {resp.status_code}")

        data = resp.json()
        content: str = data.get("markdown") or ""
        if not content:
            logger.debug("mediumapi returned empty markdown for %s", url)
            return FetchResult(error="empty markdown")

        if is_valid_content(content):
            return FetchResult(
                content=content,
                title=data.get("title", ""),
                author=_extract_medium_author(data),
                content_date=_parse_medium_date(data.get("published_at")),
            )
        logger.debug(
            "mediumapi content invalid for %s (%d chars)", url, len(content.strip())
        )
        return FetchResult(error=f"invalid content ({len(content.strip())} chars)")
    except httpx.TimeoutException:
        logger.warning("mediumapi timeout for %s — skipping tier", url)
        return FetchResult(error="TimeoutException")
    except Exception as exc:
        # Cap reason length — see jina.py for rationale.
        reason = f"{type(exc).__name__}: {exc}"[:300]
        logger.error("mediumapi error for %s — %s", url, reason, exc_info=True)
        return FetchResult(error=reason)
