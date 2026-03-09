# knowledge/fetcher/jina.py
# Tier 1: Jina Reader — free/paid markdown extraction service.

from __future__ import annotations

import logging

import httpx

from core.config import settings

from .validator import is_valid_content

logger = logging.getLogger(__name__)

_JINA_BASE = "https://r.jina.ai/"


def fetch(url: str) -> str:
    """Fetch article via Jina Reader. Returns markdown or empty string on failure."""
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
            return ""
        if resp.status_code >= 400:
            logger.warning("Jina HTTP %d for %s — skipping tier", resp.status_code, url)
            return ""
        content = resp.text
        if is_valid_content(content):
            return content
        logger.debug(
            "Jina content invalid for %s (%d chars)", url, len(content.strip())
        )
        return ""
    except httpx.TimeoutException:
        logger.warning("Jina timeout for %s — skipping Tier 1", url)
        return ""
    except Exception as exc:
        logger.warning("Jina error for %s: %s", url, exc)
        return ""
