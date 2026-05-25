# knowledge/fetcher/facebook_scraper3.py
# Facebook post fetcher — facebook-scraper3 on RapidAPI.
# Docs: https://rapidapi.com/krasnoludkolo/api/facebook-scraper3/
# pfbid-keyed (GET /post?post_id=<pfbid>); fallback when facebook_scraper_api4
# fails or is quota-exhausted.

import logging
import re

from datetime import datetime, timezone

import httpx

from core.config import settings

from .data_models import FetchResult

logger = logging.getLogger(__name__)

_API_URL = "https://facebook-scraper3.p.rapidapi.com/post"
_API_HOST = "facebook-scraper3.p.rapidapi.com"

_PFBID_RE = re.compile(r"pfbid[0-9a-zA-Z]+")


def _extract_pfbid(url: str) -> str | None:
    """Pull the pfbid token from a Facebook post URL, if present."""
    m = _PFBID_RE.search(url)
    return m.group(0) if m else None


def _format_post_markdown(results: dict) -> str:
    author = ((results.get("author") or {}).get("name") or "").strip()
    body = (results.get("message") or "").strip()
    ts = results.get("timestamp")
    post_url = (results.get("url") or "").strip()

    iso = ""
    if isinstance(ts, (int, float)):
        try:
            iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        except (OSError, ValueError):
            iso = ""

    parts: list[str] = []
    if author:
        parts.append(f"**{author}**")
    if iso:
        parts.append(f"_{iso}_")
    if parts:
        parts.append("")
    if body:
        parts.append(body)
    if post_url:
        parts.append("")
        parts.append(f"Source: {post_url}")
    return "\n".join(parts)


def fetch(url: str) -> FetchResult:
    """Fetch a Facebook post via facebook-scraper3 (RapidAPI). Pfbid-keyed."""
    if not settings.rapidapi_key:
        return FetchResult(error="RAPIDAPI_KEY not configured")

    pfbid = _extract_pfbid(url)
    if pfbid is None:
        # Older-format /posts/<numeric> or /share/p/<token> URLs don't carry
        # a pfbid; this tier can't handle them. Surface as a soft error so
        # the orchestrator records the skip.
        return FetchResult(error="no pfbid in URL")

    headers = {"x-rapidapi-key": settings.rapidapi_key, "x-rapidapi-host": _API_HOST}

    try:
        resp = httpx.get(
            _API_URL, params={"post_id": pfbid}, headers=headers, timeout=30
        )

        remaining = int(resp.headers.get("x-ratelimit-requests-remaining", 99))
        if remaining <= 5:
            logger.warning(
                "facebook-scraper3 quota low: %d requests remaining", remaining
            )
        if remaining == 0:
            return FetchResult(error="quota exhausted")

        if resp.status_code == 429:
            return FetchResult(error="HTTP 429 (rate limited)")
        if resp.status_code >= 400:
            logger.warning(
                "facebook-scraper3 HTTP %d for %s — %s",
                resp.status_code,
                url,
                resp.text[:200],
            )
            return FetchResult(error=f"HTTP {resp.status_code}")

        payload = resp.json()
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, dict):
            return FetchResult(error="unexpected response shape")

        content = _format_post_markdown(results)
        if not content.strip():
            return FetchResult(error="empty post body")

        author = ((results.get("author") or {}).get("name") or "").strip()
        # FB posts have no native title — use the body's opening line as a
        # content-derived placeholder. Extraction overwrites contents.title
        # later via apply_topic_diff. The author field stays the poster name.
        body_text = (results.get("message") or "").strip()
        first_line = body_text.split("\n", 1)[0].strip()[:120]
        return FetchResult(
            content=content,
            title=first_line or "Facebook post",
            author=author,
        )
    except httpx.TimeoutException:
        return FetchResult(error="TimeoutException")
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"[:300]
        logger.error("facebook-scraper3 error for %s — %s", url, reason, exc_info=True)
        return FetchResult(error=reason)
