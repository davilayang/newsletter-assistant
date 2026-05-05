# knowledge/parsers/tldr.py
# Parse TLDR newsletter emails and web pages into article listings.
# Pure parsing logic only; no network access, no database writes.

import logging
import re

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlparse

import httpx

from bs4 import BeautifulSoup

from knowledge.parsers.data_models import SubscriptionItemRef

logger = logging.getLogger(__name__)

# Domains to exclude from article listings (nav, footer, ads, self-links).
_EXCLUDED_DOMAINS = {
    "tldr.tech",
    "a.tldrnewsletter.com",
    "tracking.tldrnewsletter.com",
    "advertise.tldr.tech",
    "jobs.ashbyhq.com",
}

# URL path prefixes to exclude (e.g. LinkedIn profiles but not blog posts).
_EXCLUDED_PATH_PREFIXES = [
    "/in/",  # LinkedIn profiles
    "/feed/",  # LinkedIn feed
]

# Titles that are navigation/promo, not articles.
_EXCLUDED_TITLES = {
    "track your referrals here",
    "sign up",
    "advertise",
    "view online",
    "advertise with us",
    "apply here",
    "create your own role",
    "manage your subscriptions",
    "unsubscribe",
    "try fivetran free",
}

# Section headings that signal non-article content.
_FOOTER_SECTIONS = {"want to advertise in tldr", "want to work at tldr"}


def _is_excluded_url(url: str) -> bool:
    """Check if a URL belongs to an excluded domain or path."""
    match = re.match(r"https?://([^/]+)(/.*)?", url)
    if not match:
        return True
    domain = match.group(1).lower()
    path = match.group(2) or "/"
    if any(domain == d or domain.endswith(f".{d}") for d in _EXCLUDED_DOMAINS):
        return True
    return any(path.startswith(prefix) for prefix in _EXCLUDED_PATH_PREFIXES)


# ---------------------------------------------------------------------------
# Tracking URL helpers
# ---------------------------------------------------------------------------

_TRACKING_RE = re.compile(r"https?://tracking\.tldrnewsletter\.com/CL0/([^/]+)/\d/")


def _extract_real_url(tracking_url: str) -> str | None:
    """Decode the actual URL from a TLDR tracking redirect."""
    m = _TRACKING_RE.match(tracking_url)
    if not m:
        return None
    return unquote(m.group(1))


def _clean_title(raw: str) -> str:
    """Strip read-time, type tags, and bold markers from a title."""
    title = raw.strip()
    title = re.sub(r"\s*\(\d+\s+minute\s+read\)\s*$", "", title, flags=re.IGNORECASE)
    title = re.sub(
        r"\s*\((?:GitHub Repo|Tool|Repo)\)\s*$", "", title, flags=re.IGNORECASE
    )
    return title.strip()


# ---------------------------------------------------------------------------
# Email HTML parser
# ---------------------------------------------------------------------------


def parse_tldr_newsletter(html: str) -> list[SubscriptionItemRef]:
    """Parse TLDR newsletter email HTML into article listings.

    Extracts articles directly from the email HTML structure:
      <a href="tracking-url"><span><strong>Title</strong></span></a>
      followed by <span>summary</span>

    Returns deduplicated SubscriptionItemRef objects, filtering sponsors and nav links.
    """
    if not html or not html.strip():
        return []

    soup = BeautifulSoup(html, "html.parser")

    listings: list[SubscriptionItemRef] = []
    seen_urls: set[str] = set()
    sponsor_domains: set[str] = set()
    in_footer = False

    # Find all <a> tags with a <strong> child (article links)
    for a_tag in soup.find_all("a", href=True):
        strong = a_tag.find("strong")
        if not strong:
            continue

        raw_title = strong.get_text(strip=True)
        if not raw_title:
            continue

        # Check for footer sections
        if any(footer in raw_title.lower() for footer in _FOOTER_SECTIONS):
            in_footer = True
        if in_footer:
            continue

        # Skip known non-article titles
        title = _clean_title(raw_title)
        if title.lower() in _EXCLUDED_TITLES:
            continue

        # Skip sponsors and record domain
        if "(Sponsor)" in raw_title:
            href = str(a_tag["href"])
            real_url = _extract_real_url(href) or href
            domain_match = re.match(r"https?://([^/]+)", real_url)
            if domain_match:
                sponsor_domains.add(domain_match.group(1).lower())
            continue

        # Extract actual URL from tracking redirect
        href = str(a_tag["href"])
        url = _extract_real_url(href) or href
        url = url.split("?")[0].rstrip("/")

        # Skip sponsor sub-links
        domain_match = re.match(r"https?://([^/]+)", url)
        if domain_match and domain_match.group(1).lower() in sponsor_domains:
            continue

        # Skip excluded domains/paths
        if _is_excluded_url(url):
            continue

        # Skip duplicates
        if url in seen_urls:
            continue
        seen_urls.add(url)

        # Extract snippet from the next sibling <span> after the <a> tag
        snippet = ""
        # Walk up to the containing div.text-block, then get remaining text
        parent_div = a_tag.find_parent("div", class_="text-block")
        if parent_div:
            # Get all text spans that aren't inside the <a> tag
            for span in parent_div.find_all("span"):
                if span.find_parent("a"):
                    continue
                text = span.get_text(strip=True)
                if text and len(text) > 30:
                    snippet = text
                    break

        listings.append(
            SubscriptionItemRef(
                url=url,
                title=title[:200],
                snippet=snippet[:500],
            )
        )

    if 0 < len(listings) < 3:
        logger.warning(
            "Only %d listing(s) parsed from TLDR email HTML (expected 3+). "
            "The email format may have changed.",
            len(listings),
        )

    return listings


# ---------------------------------------------------------------------------
# Shortlink resolution
# ---------------------------------------------------------------------------

_SHORTLINK_HOST = "links.tldrnewsletter.com"


def _resolve_one(url: str) -> str:
    """Resolve a single TLDR shortlink via HEAD request.

    Non-shortlink URLs pass through unchanged. On failure, returns the
    original URL.
    """
    try:
        parsed = urlparse(url)
        if parsed.hostname != _SHORTLINK_HOST:
            return url
        resp = httpx.head(url, follow_redirects=False, timeout=5)
        location = resp.headers.get("location")
        if location:
            # Strip query params (utm tracking)
            return location.split("?")[0].rstrip("/")
    except Exception:
        logger.warning("Failed to resolve shortlink: %s", url, exc_info=True)
    return url


def resolve_shortlinks(
    listings: list[SubscriptionItemRef],
) -> list[SubscriptionItemRef]:
    """Resolve TLDR shortlinks to final URLs concurrently.

    Non-shortlink URLs pass through unchanged. On failure, keeps original URL.
    """
    shortlink_indices = [
        i
        for i, item in enumerate(listings)
        if urlparse(item.url).hostname == _SHORTLINK_HOST
    ]
    if not shortlink_indices:
        return listings

    urls_to_resolve = [listings[i].url for i in shortlink_indices]
    with ThreadPoolExecutor(max_workers=8) as pool:
        resolved = list(pool.map(_resolve_one, urls_to_resolve))

    result = list(listings)
    for idx, new_url in zip(shortlink_indices, resolved, strict=True):
        old = result[idx]
        result[idx] = SubscriptionItemRef(
            url=new_url, title=old.title, snippet=old.snippet, author=old.author
        )

    resolved_count = sum(
        1 for o, n in zip(urls_to_resolve, resolved, strict=True) if o != n
    )
    if resolved_count:
        logger.info(
            "Resolved %d/%d TLDR shortlinks", resolved_count, len(urls_to_resolve)
        )

    return result
