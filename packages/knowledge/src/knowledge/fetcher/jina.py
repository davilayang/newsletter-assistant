# knowledge/fetcher/jina.py
# Tier 1: Jina Reader — free/paid markdown extraction service.

import logging

import httpx

from core.config import settings

from .data_models import FetchResult
from .validator import is_valid_content

logger = logging.getLogger(__name__)

_JINA_BASE = "https://r.jina.ai/"


def fetch(url: str) -> FetchResult:
    """Fetch article via Jina Reader. Returns FetchResult with markdown content."""
    headers: dict[str, str] = {
        "X-Return-Format": "markdown",
        "X-Timeout": "20",
    }
    if settings.jina_api_key:
        headers["Authorization"] = f"Bearer {settings.jina_api_key}"

    try:
        resp = httpx.get(
            f"{_JINA_BASE}{url}",
            headers=headers,
            timeout=25,
            follow_redirects=True,
        )
        if resp.status_code == 429:
            logger.warning("Jina rate-limited (429) for %s — skipping tier", url)
            return FetchResult(error="HTTP 429 (rate limited)")
        if resp.status_code >= 400:
            logger.warning("Jina HTTP %d for %s — skipping tier", resp.status_code, url)
            return FetchResult(error=f"HTTP {resp.status_code}")
        content = resp.text
        if is_valid_content(content):
            return FetchResult(content=content)
        logger.debug(
            "Jina content invalid for %s (%d chars)", url, len(content.strip())
        )
        return FetchResult(error=f"invalid content ({len(content.strip())} chars)")
    except httpx.TimeoutException:
        logger.warning("Jina timeout for %s — skipping Tier 1", url)
        return FetchResult(error="TimeoutException")
    except Exception as exc:
        # Cap reason length — some libraries embed entire HTML error pages
        # in str(exc), which would balloon the orchestrator's aggregated
        # summary log line. Full traceback still goes to logs via exc_info.
        reason = f"{type(exc).__name__}: {exc}"[:300]
        logger.error("Jina error for %s — %s", url, reason, exc_info=True)
        return FetchResult(error=reason)
