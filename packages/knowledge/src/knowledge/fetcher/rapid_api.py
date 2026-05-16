# knowledge/fetcher/rapid_api.py
# Tier 2: mediumapi.com via RapidAPI — handles Medium paywall.

import logging
import re

from datetime import date, datetime, timezone
from html.parser import HTMLParser

import httpx

from core.config import settings

from .data_models import FetchResult
from .validator import is_valid_content

logger = logging.getLogger(__name__)

_MEDIUMAPI_URL = "https://medium2.p.rapidapi.com/article/{article_id}/markdown"

_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


class _OGParser(HTMLParser):
    """Minimal SAX-style parser that extracts three meta tags from <head>."""

    def __init__(self) -> None:
        super().__init__()
        self.og_title = ""
        self.author = ""
        self.published_time = ""
        self._in_head = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self._in_head:
            return
        if tag == "body":
            self._in_head = False
            return
        if tag != "meta":
            return
        a = dict(attrs)
        prop = a.get("property", "") or ""
        name = a.get("name", "") or ""
        content = a.get("content", "") or ""
        if prop == "og:title" and not self.og_title:
            self.og_title = content
        elif name == "author" and not self.author:
            self.author = content
        elif prop == "article:published_time" and not self.published_time:
            self.published_time = content


def _fetch_medium_og_metadata(url: str) -> tuple[str, str, str]:
    """Fetch ``url`` directly and extract OG/meta fields from the HTML <head>.

    Returns ``(title, author, published_time_str)`` or ``("", "", "")`` on any failure.
    The caller is responsible for interpreting published_time_str with _parse_medium_date.
    """
    try:
        resp = httpx.get(
            url,
            headers={"User-Agent": _BROWSER_UA},
            timeout=10,
            follow_redirects=True,
        )
        if resp.status_code >= 400:
            return ("", "", "")
        parser = _OGParser()
        parser.feed(resp.text)
        return (parser.og_title, parser.author, parser.published_time)
    except Exception:
        return ("", "", "")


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
            api_title = data.get("title", "")
            api_author = _extract_medium_author(data)
            api_date = _parse_medium_date(data.get("published_at"))

            # OG fallback: only fetched when the API returned no metadata.
            if not (api_title or api_author):
                og_title, og_author, og_pub = _fetch_medium_og_metadata(url)
                return FetchResult(
                    content=content,
                    title=og_title,
                    author=og_author,
                    content_date=api_date or _parse_medium_date(og_pub or None),
                )

            return FetchResult(
                content=content,
                title=api_title,
                author=api_author,
                content_date=api_date,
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
