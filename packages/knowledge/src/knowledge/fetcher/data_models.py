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
        error: Short reason string when ``content`` is empty. Used by
            NA-local tiers (today, only ``kp_queue_cache``); service-backed
            fetches surface failures through ``ServiceFetchFailed`` exceptions
            in ``service_client`` instead.
        content_date: Publication date when the tier surfaces it.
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
    fetch_tier: str = ""
