# knowledge/parsers/the_batch.py
# Parser for "The Batch" (DeepLearning.AI) newsletter emails.

from __future__ import annotations

import email
import re

from dataclasses import dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING

from bs4 import BeautifulSoup, Tag
from markdownify import markdownify

if TYPE_CHECKING:
    pass

_TRIVIAL_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"^News$",
        r"^Subscribe$",
        r"Submit a tip",
        r"Work With Andrew Ng",
        r"Learn More About AI With Data Points",
        r"A MESSAGE FROM DEEPLEARNING\.AI",
        r"Unsubscribe",
        r"Manage preferences",
        r"Build and Train",
        r"Enroll now",
    ]
]


def _is_trivial(text: str) -> bool:
    return any(pat.search(text) for pat in _TRIVIAL_PATTERNS)


@dataclass
class BatchSection:
    title: str
    content_md: str
    newsletter_date: date | None = field(default=None)


def _html_to_md(html: str) -> str:
    md = markdownify(html, strip=["img"], newline_style="backslash")
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


def _is_letter_stop(div: Tag) -> bool:
    if div.find("h1"):
        return True
    h2 = div.find("h2")
    if h2 and re.search(r"A MESSAGE FROM", h2.get_text(), re.IGNORECASE):
        return True
    return False


def _extract_andrew_letter(soup: BeautifulSoup) -> BatchSection | None:
    dear_tag = soup.find(string=re.compile(r"Dear friends", re.IGNORECASE))
    if dear_tag is None:
        return None

    letter_div = dear_tag.find_parent("div", class_="hs_cos_wrapper_type_rich_text")
    if letter_div is None:
        return None

    parts: list[str] = [str(letter_div)]

    wrapper = letter_div.parent
    if wrapper is not None:
        current: Tag | None = wrapper.next_sibling  # type: ignore[assignment]
        while current is not None:
            if not isinstance(current, Tag):
                current = current.next_sibling  # type: ignore[assignment]
                continue

            rt = current.find("div", class_="hs_cos_wrapper_type_rich_text")
            if rt is not None:
                if _is_letter_stop(rt):
                    break
                parts.append(str(rt))

            current = current.next_sibling  # type: ignore[assignment]

    combined_html = "\n".join(parts)
    md = _html_to_md(combined_html)

    md = re.sub(r"^.*Subscribe.*$\n?", "", md, flags=re.MULTILINE)
    md = re.sub(r"^.*Submit a tip.*$\n?", "", md, flags=re.MULTILINE)

    md = md.strip()
    if not md:
        return None

    return BatchSection(title="Letter from Andrew Ng", content_md=md)


def extract_web_view_url(html: str) -> str | None:
    """Extract the 'View in browser' link from The Batch email HTML."""
    if not html or not html.strip():
        return None
    soup = BeautifulSoup(html, "html.parser")
    for a_tag in soup.find_all("a"):
        text = a_tag.get_text(strip=True)
        if re.search(r"View in browser", text, re.IGNORECASE) and a_tag.get("href"):
            return str(a_tag["href"])
    return None


def parse_the_batch_html(html: str) -> str:
    """Parse The Batch newsletter HTML and return full content as markdown."""
    if not html or not html.strip():
        return ""

    soup = BeautifulSoup(html, "html.parser")
    parts: list[str] = []

    letter = _extract_andrew_letter(soup)
    if letter is not None:
        parts.append(f"## {letter.title}\n\n{letter.content_md}")

    h1_tags = soup.find_all("h1")
    for h1 in h1_tags:
        title = h1.get_text(strip=True)
        if not title or _is_trivial(title):
            continue

        rich_div = h1.find_parent("div", class_="hs_cos_wrapper_type_rich_text")
        if rich_div is None:
            continue

        md = _html_to_md(str(rich_div))
        if not md:
            continue

        parts.append(f"## {title}\n\n{md}")

    return "\n\n".join(parts)


def parse_the_batch_eml(raw_eml: str) -> tuple[str, date | None, str]:
    """Parse a raw .eml file for The Batch newsletter."""
    msg = email.message_from_string(raw_eml)
    subject = msg.get("Subject", "")

    newsletter_date: date | None = None
    date_str = msg.get("Date")
    if date_str:
        try:
            newsletter_date = parsedate_to_datetime(date_str).date()
        except Exception:
            pass

    html_body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            if ct == "text/html":
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    charset = part.get_content_charset() or "utf-8"
                    html_body = payload.decode(charset, errors="replace")
                    break
    else:
        ct = msg.get_content_type()
        if ct == "text/html":
            payload = msg.get_payload(decode=True)
            if isinstance(payload, bytes):
                charset = msg.get_content_charset() or "utf-8"
                html_body = payload.decode(charset, errors="replace")

    content_md = parse_the_batch_html(html_body)
    return subject, newsletter_date, content_md
