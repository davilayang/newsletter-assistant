# knowledge/fetcher/rss.py
# Thin HTTP wrapper for fetching podcast RSS/Atom feed XML.
# No parsing — returns raw XML for the caller to process.

import httpx

_USER_AGENT = "newsletter-assistant/1.0 (RSS fetcher)"


def fetch_feed(feed_url: str, *, timeout: float = 10.0) -> str:
    """Fetch a podcast RSS/Atom feed and return the raw XML string.

    Args:
        feed_url: The URL of the RSS/Atom feed.
        timeout: HTTP request timeout in seconds. Defaults to 10.

    Returns:
        Raw XML string of the feed.

    Raises:
        httpx.HTTPStatusError: On non-2xx HTTP responses.
        httpx.HTTPError: On network failures or timeouts.
    """
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        resp = client.get(
            feed_url,
            headers={"User-Agent": _USER_AGENT},
        )
        resp.raise_for_status()
        return resp.text
