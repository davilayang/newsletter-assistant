from dataclasses import dataclass
from datetime import date


@dataclass
class FetchResult:
    """Unified return type for every fetcher module.

    Attributes:
        content: The fetched article/transcript body as markdown or plain text.
            Empty string signals the tier failed.
        title: Article/video title extracted by the tier, when available.
        author: Author/channel name extracted by the tier, when available.
        error: Short reason string when ``content`` is empty. Conventions:

            - HTTP failures: ``"HTTP 403"``, ``"HTTP 429 (rate limited)"``
            - Library exceptions: ``f"{type(exc).__name__}: {exc}"`` —
              e.g. ``"IpBlocked: YouTube is blocking requests..."``,
              ``"TimeoutException"``
            - Validation failures: ``"invalid content (123 chars)"``,
              ``"empty markdown"``, ``"no results returned"``
            - Configuration: ``"TAVILY_API_KEY not configured"``,
              ``"quota exhausted"``
    """

    content: str = ""
    title: str = ""
    author: str = ""
    error: str = ""
    content_date: date | None = None
