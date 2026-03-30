# knowledge/parsers — Newsletter email parsers.
#
# Each module exports a parse function that takes raw email HTML
# and returns cleaned markdown content.

from knowledge.parsers.boring_cashcow import CashCowSection, parse_cashcow_html
from knowledge.parsers.medium import Listing, parse_medium_newsletter
from knowledge.parsers.the_batch import extract_web_view_url, parse_the_batch_html
from knowledge.parsers.tldr import (
    extract_view_online_url as extract_tldr_view_online_url,
)
from knowledge.parsers.tldr import (
    parse_tldr_markdown,
)

__all__ = [
    "Listing",
    "parse_medium_newsletter",
    "extract_web_view_url",
    "parse_the_batch_html",
    "CashCowSection",
    "parse_cashcow_html",
    "extract_tldr_view_online_url",
    "parse_tldr_markdown",
]
