# knowledge/fetcher/facebook_scraper_api4.py
# URL-classification helper. Facebook post fetching itself runs in kp's
# standalone fetcher service after the Phase 4 cutover; this module is
# helpers-only. Kept (not deleted) because `orchestrator.source_key_for_url`
# uses `is_facebook_url` at dispatch time, before any HTTP call.

from urllib.parse import urlparse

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
