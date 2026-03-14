# knowledge/fetcher/tavily.py
# Tavily Extract — general-purpose URL content extraction.

from __future__ import annotations

import logging

from core.config import settings

from .validator import is_valid_content

logger = logging.getLogger(__name__)


def fetch(url: str) -> str:
    """Fetch article via Tavily Extract. Returns markdown or empty string on failure."""
    if not settings.tavily_api_key:
        logger.debug("TAVILY_API_KEY not configured — skipping tier")
        return ""

    try:
        from tavily import TavilyClient

        client = TavilyClient(api_key=settings.tavily_api_key)
        response = client.extract(urls=[url])
        results = response.get("results", [])
        if not results:
            logger.debug("Tavily returned no results for %s", url)
            return ""

        content: str = results[0].get("raw_content", "")
        if is_valid_content(content):
            return content

        logger.debug(
            "Tavily content invalid for %s (%d chars)", url, len(content.strip())
        )
        return ""
    except Exception as exc:
        logger.warning("Tavily error for %s: %s", url, exc)
        return ""
