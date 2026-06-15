from dataclasses import dataclass, field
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
        content_date: Publication date when the tier surfaces it.
        tier_log: Per-tier provenance from kp's fetcher service. Empty for
            NA-local tiers. Each entry is the service's tier_log dict
            (``tier``, ``status``, ``chars``, ``error_kind``, etc.).
        etag: Content-keyed etag returned by kp's fetcher. Plumbed through
            for future staleness-guard / cache-invalidation work; not yet
            consulted by NA's local cache layer.
        fetch_tier: Tier-name attribution. Set by service-backed fetches
            from kp's ``tier_used`` (e.g. ``"jina"``, ``"rapidapi"``,
            ``"pymupdf4llm"``). Empty for local fetches — the orchestrator
            attributes the local tier name externally before persisting.
    """

    content: str = ""
    title: str = ""
    author: str = ""
    error: str = ""
    content_date: date | None = None
    tier_log: list[dict] = field(default_factory=list)
    etag: str = ""
    fetch_tier: str = ""
