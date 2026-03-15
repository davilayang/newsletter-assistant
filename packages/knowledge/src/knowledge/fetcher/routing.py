# knowledge/fetcher/routing.py
# Source-aware fetch tier routing.
#
# Returns an ordered list of (tier_name, fetch_fn) pairs for a given URL.
# Used by both the agent (single-URL with voice updates) and the orchestrator (batch).

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

import yaml

from core.config import settings

from . import jina, rapid_api, tavily

_NEWSLETTERS_PATH = Path(__file__).parents[5] / "config" / "newsletters.yaml"


def _load_medium_domains() -> set[str]:
    """Load Medium platform domains from newsletters.yaml."""
    with _NEWSLETTERS_PATH.open() as f:
        data = yaml.safe_load(f)
    return set(data.get("medium", {}).get("domains", []))


_MEDIUM_DOMAINS = _load_medium_domains()


def is_medium_url(url: str) -> bool:
    """Check if a URL belongs to a Medium-hosted domain."""
    try:
        hostname = urlparse(url).hostname or ""
    except Exception:
        return False
    # Strip leading www.
    hostname = hostname.removeprefix("www.")
    return hostname in _MEDIUM_DOMAINS


def source_key_for_url(url: str) -> str:
    """Derive a source_key from a URL for storage purposes."""
    if is_medium_url(url):
        return "medium"
    return "web"


FetchTier = tuple[str, Callable[[str], str]]


def get_fetch_tiers(url: str) -> list[FetchTier]:
    """Return ordered (tier_name, fetch_fn) pairs for a URL.

    Medium URLs: Jina → RapidAPI → (future: Jina cookie-forward)
    Other URLs:  Jina → Tavily
    """

    if is_medium_url(url):
        tiers: list[FetchTier] = [("jina", jina.fetch)]
        if settings.rapidapi_key:
            tiers.append(("rapidapi", rapid_api.fetch))
        # TODO: jina.fetch_with_cookies for paywalled Medium content
        return tiers

    # Generic flow
    tiers = [("jina", jina.fetch)]
    if settings.tavily_api_key:
        tiers.append(("tavily", tavily.fetch))
    return tiers
