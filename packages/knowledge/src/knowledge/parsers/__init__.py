# knowledge/parsers — Newsletter email parsers.
#
# Each module exports a parse function that takes raw email HTML
# and returns structured items (Article or section dataclasses).

from knowledge.parsers.boring_cashcow import CashCowSection, parse_cashcow_html
from knowledge.parsers.medium import Article, parse_medium_newsletter
from knowledge.parsers.the_batch import BatchSection, parse_the_batch_html

__all__ = [
    "Article",
    "parse_medium_newsletter",
    "BatchSection",
    "parse_the_batch_html",
    "CashCowSection",
    "parse_cashcow_html",
]
