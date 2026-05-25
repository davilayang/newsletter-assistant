# knowledge/fetcher/facebook_scraper_api4.py
# Facebook post fetcher — facebook-scraper-api4 on RapidAPI.
# Docs: https://rapidapi.com/oussemaf/api/facebook-scraper-api4/
# URL-keyed (GET /get_facebook_post_details?link=<full URL>). Primary FB tier.

import logging

from urllib.parse import urlparse

import httpx

from core.config import settings

from .data_models import FetchResult

logger = logging.getLogger(__name__)

_FB_API_URL = "https://facebook-scraper-api4.p.rapidapi.com/get_facebook_post_details"
_FB_API_HOST = "facebook-scraper-api4.p.rapidapi.com"

# Bare hosts allowed; any *.facebook.com subdomain also matches via suffix.
# Suffix match anchors on `.facebook.com` so spoofs like `facebook.example.com`
# stay rejected.
_FB_BARE_HOSTS = frozenset({"facebook.com", "fb.com", "fb.watch"})


def is_facebook_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").removeprefix("www.")
    except Exception:
        return False
    if host in _FB_BARE_HOSTS:
        return True
    return host.endswith(".facebook.com")


def _extract_post(payload: object) -> dict | None:
    """Pull the first post object out of the API response."""
    if isinstance(payload, list) and payload:
        first = payload[0]
        return first if isinstance(first, dict) else None
    if isinstance(payload, dict):
        return payload
    return None


def _format_post_markdown(post: dict) -> str:
    """Render the post as markdown — body first, then minimal metadata footer."""
    values = post.get("values") or {}
    details = post.get("details") or {}
    shared = values.get("shared_post_details") or {}

    body = (values.get("text") or "").strip()
    author = (shared.get("name") or "").strip()
    publish_time = (values.get("publish_time") or "").strip()
    post_link = (details.get("post_link") or "").strip()

    parts: list[str] = []
    if author:
        parts.append(f"**{author}**")
    if publish_time:
        parts.append(f"_{publish_time}_")
    if parts:
        parts.append("")  # blank line before body
    if body:
        parts.append(body)
    if post_link:
        parts.append("")
        parts.append(f"Source: {post_link}")
    return "\n".join(parts)


def fetch(url: str) -> FetchResult:
    """Fetch a Facebook post via the RapidAPI scraper."""
    if not settings.rapidapi_key:
        return FetchResult(error="RAPIDAPI_KEY not configured")

    headers = {
        "x-rapidapi-key": settings.rapidapi_key,
        "x-rapidapi-host": _FB_API_HOST,
    }

    try:
        resp = httpx.get(_FB_API_URL, params={"link": url}, headers=headers, timeout=30)

        remaining = int(resp.headers.get("x-ratelimit-requests-remaining", 99))
        if remaining <= 10:
            logger.warning("RapidAPI FB quota low: %d requests remaining", remaining)
        if remaining == 0:
            return FetchResult(error="quota exhausted")

        if resp.status_code == 429:
            logger.warning("facebook-scraper rate-limited (429) for %s", url)
            return FetchResult(error="HTTP 429 (rate limited)")
        if resp.status_code >= 400:
            logger.warning(
                "facebook-scraper HTTP %d for %s — %s",
                resp.status_code,
                url,
                resp.text[:200],
            )
            return FetchResult(error=f"HTTP {resp.status_code}")

        post = _extract_post(resp.json())
        if post is None:
            return FetchResult(error="unexpected response shape")

        content = _format_post_markdown(post)
        if not content.strip():
            return FetchResult(error="empty post body")

        values = post.get("values") or {}
        shared = values.get("shared_post_details") or {}
        # FB posts have no native title — use the body's opening line as a
        # content-derived placeholder. Extraction overwrites contents.title
        # later via apply_topic_diff. The author field stays the poster name.
        body_text = (values.get("text") or "").strip()
        first_line = body_text.split("\n", 1)[0].strip()[:120]
        return FetchResult(
            content=content,
            title=first_line or "Facebook post",
            author=(shared.get("name") or "").strip(),
        )
    except httpx.TimeoutException:
        return FetchResult(error="TimeoutException")
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"[:300]
        logger.error("facebook-scraper error for %s — %s", url, reason, exc_info=True)
        return FetchResult(error=reason)
