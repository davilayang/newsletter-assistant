# knowledge/fetcher/tavily.py
# Tavily Extract — general-purpose URL content extraction.

import logging

from core.config import settings

from .data_models import FetchResult
from .validator import is_valid_content

logger = logging.getLogger(__name__)


def fetch(url: str) -> FetchResult:
    """Fetch article via Tavily Extract. Returns FetchResult with markdown content."""
    if not settings.tavily_api_key:
        logger.debug("TAVILY_API_KEY not configured — skipping tier")
        return FetchResult()

    try:
        from tavily import TavilyClient

        client = TavilyClient(api_key=settings.tavily_api_key)
        response = client.extract(urls=[url])
        results = response.get("results", [])
        if not results:
            logger.debug("Tavily returned no results for %s", url)
            return FetchResult()

        content: str = results[0].get("raw_content", "")
        if is_valid_content(content):
            return FetchResult(content=content)

        logger.debug(
            "Tavily content invalid for %s (%d chars)", url, len(content.strip())
        )
        return FetchResult()
    except Exception as exc:
        logger.warning("Tavily error for %s: %s", url, exc)
        return FetchResult()
