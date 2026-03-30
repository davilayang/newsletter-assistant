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
    "www.linkedin.com",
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
    """Check if a URL belongs to an excluded domain."""
    # Extract domain from URL
    match = re.match(r"https?://([^/]+)", url)
    if not match:
        return True
    domain = match.group(1).lower()
    return any(domain == d or domain.endswith(f".{d}") for d in _EXCLUDED_DOMAINS)


def parse_tldr_markdown(markdown: str) -> list[Listing]:
    """Parse Jina Reader markdown from a TLDR web page into article listings.

    Expects markdown with sections like:
        # **Section Name**
        [**Article Title (X minute read)**](url)
        Summary paragraph...

    Filters out sponsors, nav links, and footer content.
    """
    if not markdown or not markdown.strip():
        return []

    listings: list[Listing] = []
    seen_urls: set[str] = set()
    in_footer = False

    # Split into lines for sequential processing
    lines = markdown.split("\n")

    for i, line in enumerate(lines):
        stripped = line.strip()

        # Detect footer sections → stop processing
        lower = stripped.lower()
        if any(footer in lower for footer in _FOOTER_SECTIONS):
            in_footer = True
            continue
        if in_footer:
            continue

        # Skip sponsor entries
        if "(Sponsor)" in stripped:
            continue

        # Match article links: [**Title (X minute read)**](url) or [**Title**](url)
        match = re.match(r"\[(?:\*\*)?(.+?)(?:\*\*)?\]\((https?://[^\)]+)\)", stripped)
        if not match:
            continue

        title = match.group(1).strip()
        url = match.group(2).strip()

        # Strip trailing markdown bold markers and read-time from title
        title = re.sub(r"\*\*$", "", title).strip()

        # Skip excluded domains
        if _is_excluded_url(url):
            continue

        # Skip if already seen
        if url in seen_urls:
            continue
        seen_urls.add(url)

        # Look ahead for snippet (next non-empty line that isn't a link or heading)
        snippet = ""
        for j in range(i + 1, min(i + 4, len(lines))):
            next_line = lines[j].strip()
            if not next_line:
                continue
            # Stop if it's another link, heading, or section marker
            if next_line.startswith("[") or next_line.startswith("#"):
                break
            snippet = next_line
            break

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
