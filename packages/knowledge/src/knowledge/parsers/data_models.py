# knowledge/parsers/data_models.py
# Shared dataclasses used by parser modules.
# Naming mirrors knowledge/fetcher/data_models.py for cross-package consistency.

from dataclasses import dataclass, field


@dataclass
class SubscriptionItemRef:
    """A single content item extracted from a newsletter or feed.

    Used by Medium / TLDR HTML parsers and the podcast RSS parser. The
    ``youtube_url`` field is only populated by the podcast parser when an
    episode's show notes contain a YouTube link; other parsers leave it None.
    """

    url: str
    title: str
    author: str = ""
    snippet: str = ""
    tags: list[str] = field(default_factory=list)
    youtube_url: str | None = None
