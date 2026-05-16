# knowledge/fetcher/jina.py
# Tier 1: Jina Reader — free/paid markdown extraction service.

import logging

from datetime import date, datetime
from email.utils import parsedate_to_datetime

import httpx

from core.config import settings

from .data_models import FetchResult
from .validator import is_valid_content

logger = logging.getLogger(__name__)

_JINA_BASE = "https://r.jina.ai/"

_PRELUDE_KEYS = ("Title", "URL Source", "Published Time")
_BODY_MARKER = "Markdown Content:"


def _parse_prelude(raw: str) -> tuple[dict[str, str], str]:
    """Return (parsed_fields, body_without_prelude).

    Tolerant: missing keys default to absent, missing marker leaves raw unchanged.
    """
    marker_idx = raw.find(_BODY_MARKER)
    if marker_idx < 0:
        return {}, raw
    head = raw[:marker_idx]
    body = raw[marker_idx + len(_BODY_MARKER) :].lstrip("\n")
    fields: dict[str, str] = {}
    for line in head.splitlines():
        for key in _PRELUDE_KEYS:
            prefix = f"{key}: "
            if line.startswith(prefix):
                fields[key] = line[len(prefix) :].strip()
    return fields, body


def _parse_jina_date(raw: str) -> date | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.rstrip("Z").replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(raw).date()
    except (TypeError, ValueError):
        return None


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
            fields, body = _parse_prelude(content)
            if not body.strip():
                return FetchResult(error="prelude with empty body")
            return FetchResult(
                content=body,
                title=fields.get("Title", ""),
                content_date=_parse_jina_date(fields.get("Published Time", "")),
            )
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
