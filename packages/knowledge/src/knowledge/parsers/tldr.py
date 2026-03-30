# knowledge/parsers/tldr.py
# Parse TLDR newsletter web pages (fetched via Jina Reader) into article listings.
# Pure parsing logic only; no network access, no database writes.
#
# TODO: Add a parse_tldr_email_html(html) function that extracts articles
# directly from the email HTML (titles, URLs, summaries are all in <a>+<span>
# tags). This would skip the View Online → Jina step and be faster/more
# reliable. Use as fallback when extract_view_online_url returns None.

import logging
import re

from bs4 import BeautifulSoup

from knowledge.parsers.medium import Listing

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


def extract_view_online_url(html: str) -> str | None:
    """Extract the 'View Online' link from a TLDR newsletter email HTML."""
    if not html or not html.strip():
        return None
    soup = BeautifulSoup(html, "html.parser")
    for a_tag in soup.find_all("a"):
        text = a_tag.get_text(strip=True)
        if re.search(r"View Online", text, re.IGNORECASE) and a_tag.get("href"):
            return str(a_tag["href"])
    return None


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


def parse_tldr_markdown(markdown: str) -> list[Listing]:
    """Parse Jina Reader markdown from a TLDR web page into article listings.

    Handles both newline-separated and inline formats from Jina Reader.
    Matches patterns like: [**Title (X minute read)**](url)

    Filters out sponsors, nav links, and footer content.
    """
    if not markdown or not markdown.strip():
        return []

    # Truncate at footer sections
    for footer in _FOOTER_SECTIONS:
        idx = markdown.lower().find(footer)
        if idx != -1:
            markdown = markdown[:idx]

    listings: list[Listing] = []
    seen_urls: set[str] = set()
    sponsor_domains: set[str] = set()

    # Find all markdown links: [title](url)
    # Use finditer to get positions for snippet extraction
    link_re = re.compile(r"\[(?:\*\*)?(.+?)(?:\*\*)?\]\((https?://[^\)]+)\)")

    matches = list(link_re.finditer(markdown))
    for i, match in enumerate(matches):
        title = match.group(1).strip()
        url = match.group(2).strip()

        # Strip trailing bold markers and read-time suffix
        title = re.sub(r"\*\*$", "", title).strip()
        title = re.sub(
            r"\s*\(\d+\s+minute\s+read\)\s*$", "", title, flags=re.IGNORECASE
        ).strip()
        title = re.sub(
            r"\s*\((?:GitHub Repo|Tool|Repo)\)\s*$", "", title, flags=re.IGNORECASE
        ).strip()

        # Skip known non-article titles
        if title.lower() in _EXCLUDED_TITLES:
            continue

        # Skip sponsors and record their domain to filter sub-links
        if "(Sponsor)" in title:
            domain_match = re.match(r"https?://([^/]+)", url)
            if domain_match:
                sponsor_domains.add(domain_match.group(1).lower())
            continue

        # Skip sub-links within sponsor blocks (same domain as a sponsor)
        domain_match = re.match(r"https?://([^/]+)", url)
        if domain_match and domain_match.group(1).lower() in sponsor_domains:
            continue

        # Strip query params (tracking UTMs etc.)
        url = url.split("?")[0].rstrip("/")

        # Skip excluded domains
        if _is_excluded_url(url):
            continue

        # Skip duplicates
        if url in seen_urls:
            continue
        seen_urls.add(url)

        # Extract snippet: text between this link's end and the next link's start
        snippet = ""
        end_pos = match.end()
        next_pos = matches[i + 1].start() if i + 1 < len(matches) else len(markdown)
        between = markdown[end_pos:next_pos].strip()
        # Clean up: remove leading section headers and take the first sentence/paragraph
        between = re.sub(r"^[#*\s]+[^[]*?#\s*\*\*[^*]+\*\*\s*", "", between).strip()
        if between and not between.startswith("[") and not between.startswith("#"):
            # Take up to the first section header or link
            snippet = re.split(r"\s*[#\[]", between)[0].strip()

        listings.append(
            Listing(
                url=url,
                title=title[:200],
                snippet=snippet[:500],
            )
        )

    if 0 < len(listings) < 3:
        logger.warning(
            "Only %d listing(s) parsed from TLDR web page (expected 3+). "
            "The page format may have changed.",
            len(listings),
        )

    return listings
