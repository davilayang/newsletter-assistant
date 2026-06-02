# agent/subscriptions/_handlers.py
# Per-source-type hooks the subscription tool layer calls uniformly so it
# stays free of `if cfg["type"] == X` branches. See `SourceHandler` below
# for the three-hook contract; register new sources in `_HANDLERS`.

from typing import Protocol

from core.config_loaders import TierName
from knowledge.fetcher.kp_queue import load_extraction_md, lookup_notion_page_id

from agent.subscriptions.from_kp_queue import mark_consumed


class SourceHandler(Protocol):
    """Three-surface contract every per-source handler implements.

    All methods take ``url`` so handlers can vary behaviour per item; in
    practice most handlers ignore it. ``post_fetch`` runs only after a
    non-empty content body has been returned by the orchestrator — the
    tool layer guards on that before calling.
    """

    def prefix_tiers(self, url: str) -> list[TierName]:
        ...

    def extract_override(self, url: str, content: str) -> str | None:
        ...

    def post_fetch(self, url: str) -> None:
        ...


class _NoopHandler:
    def prefix_tiers(self, url: str) -> list[TierName]:
        return []

    def extract_override(self, url: str, content: str) -> str | None:
        return None

    def post_fetch(self, url: str) -> None:
        return None


class _KpQueueHandler:
    """kp_queue: prepend the ``kp_queue_cache`` tier, surface kp's
    Topic Card in place of NA's sub-agent extract, and flip Notion
    ``Consumed=true`` post-drilldown. Tier-availability gating means
    this handler can always emit ``kp_queue_cache`` — orchestrator
    drops it when ``KP_QUEUE_DB_PATH`` is unset.
    """

    def prefix_tiers(self, url: str) -> list[TierName]:
        return ["kp_queue_cache"]

    def extract_override(self, url: str, content: str) -> str | None:
        return load_extraction_md(url)

    def post_fetch(self, url: str) -> None:
        page_id = lookup_notion_page_id(url)
        if page_id:
            mark_consumed(page_id)


_HANDLERS: dict[str, SourceHandler] = {
    "kp_queue": _KpQueueHandler(),
}
_NOOP: SourceHandler = _NoopHandler()


def get_handler(source_type: str) -> SourceHandler:
    """Return the handler for ``source_type`` or a no-op fallback for types
    that have no special behaviour."""
    return _HANDLERS.get(source_type, _NOOP)
