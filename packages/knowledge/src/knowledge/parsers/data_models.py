# knowledge/parsers/data_models.py
# Shared dataclasses used by parser modules.
# Naming mirrors knowledge/fetcher/data_models.py for cross-package consistency.

from dataclasses import dataclass, field


@dataclass
class SubscriptionItemRef:
    """A single content item extracted from a newsletter or feed.

    Used by Medium / TLDR HTML parsers, the podcast RSS parser, and the
    YouTube playlist parser.
    """

    url: str
    title: str
    author: str = ""
    snippet: str = ""
    tags: list[str] = field(default_factory=list)
