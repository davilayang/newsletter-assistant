# knowledge/parsers/medium.py
# Parse Medium newsletter HTML emails — extract article listing cards.
# Pure parsing logic only; no network access, no database writes.

from __future__ import annotations

import logging
import re

from dataclasses import dataclass, field
from urllib.parse import urlparse

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_ARTICLE_URL_RE = re.compile(
    r"^https?://(?:medium\.com|towardsdatascience\.com|betterprogramming\.pub"
    r"|levelup\.gitconnected\.com|pub\.towardsai\.net)"
    r"/\S+-[a-f0-9]{8,12}$"
)
_EXCLUDED_PATH_PREFIXES = ("/jobs-at-medium/",)
_MIN_EXPECTED_LISTINGS = 10


@dataclass
class Listing:
    url: str
    title: str
    author: str = ""
    snippet: str = ""
    tags: list[str] = field(default_factory=list)


# Backwards-compatible alias
Article = Listing


def parse_medium_newsletter(html_body: str) -> list[Listing]:
    """Extract article listing cards from a Medium newsletter HTML body.

    Returns deduplicated Listing objects (URL is the dedup key), capped at 20.
    """
    soup = BeautifulSoup(html_body, "html.parser")

    url_order: list[str] = []
    url_tags: dict[str, list] = {}
    for a_tag in soup.find_all("a", href=True):
        raw_url: str = str(a_tag["href"])
        clean_url = raw_url.split("?")[0].rstrip("/")
        if not _ARTICLE_URL_RE.match(clean_url):
            continue
        path = urlparse(clean_url).path
        if any(path.startswith(prefix) for prefix in _EXCLUDED_PATH_PREFIXES):
            continue
        if clean_url not in url_tags:
            url_order.append(clean_url)
            url_tags[clean_url] = []
        url_tags[clean_url].append(a_tag)

    listings: list[Listing] = []
    for clean_url in url_order:
        title = ""
        snippet = ""
        author = ""
        for a_tag in url_tags[clean_url]:
            h2 = a_tag.find("h2")
            candidate = (
                h2.get_text(" ", strip=True) if h2 else a_tag.get_text(" ", strip=True)
            )
            if candidate:
                title = candidate
                h3 = a_tag.find("h3")
                snippet = h3.get_text(" ", strip=True) if h3 else ""
                break

        if not author and url_tags[clean_url]:
            card = url_tags[clean_url][0]
            for _ in range(10):
                card = card.parent
                if card is None:
                    break
                _profile_re = re.compile(r"https?://medium\.com/@[^/?]+(?:\?|$)")
                for author_link in card.find_all("a", href=_profile_re):
                    name = author_link.get_text(" ", strip=True).strip()
                    if name:
                        author = name
                        break
                if author:
                    break

        listings.append(
            Listing(
                url=clean_url,
                title=title[:200],
                author=author[:100],
                snippet=snippet[:500],
            )
        )
        if len(listings) == 20:
            break

    if 0 < len(listings) < _MIN_EXPECTED_LISTINGS:
        logger.warning(
            "Only %d listing(s) parsed from newsletter email (expected %d+). "
            "Medium may have changed their email format — check _ARTICLE_URL_RE.",
            len(listings),
            _MIN_EXPECTED_LISTINGS,
        )

    return listings
