# agent/subscriptions/_handlers.py
# Per-source-type behaviour hooks that the subscription tool layer calls
# uniformly. Each handler exposes the two surfaces a source can need to
# customise around an otherwise-uniform `fetch_and_cache` call:
#
#   prefix_tiers(url) → list of tier names to prepend before `tiers_for_url`
#   post_fetch(url)   → side effect after content is successfully fetched
#
# Add a new hook by registering a handler in `_HANDLERS`. The tool stays
# generic — no `if cfg["type"] == X` checks at the call site.

from typing import Protocol

from core.config_loaders import TierName
from knowledge.fetcher.kp_queue import lookup_notion_page_id

from agent.subscriptions.from_kp_queue import mark_consumed


class SourceHandler(Protocol):
    """Two-surface contract every per-source handler implements.

    Both methods take `url` so handlers can vary behaviour per item; in
    practice most handlers ignore it. ``post_fetch`` runs only after a
    non-empty content body has been returned by the orchestrator — the
    tool layer guards on that before calling.
    """

    def prefix_tiers(self, url: str) -> list[TierName]:
        ...

    def post_fetch(self, url: str) -> None:
        ...


class _NoopHandler:
    def prefix_tiers(self, url: str) -> list[TierName]:
        return []

    def post_fetch(self, url: str) -> None:
        return None


class _KpQueueHandler:
    """kp_queue: prepend the local extraction cache as a fetcher tier and
    flip Notion ``Consumed=true`` after a successful drilldown.

    Tier availability (``KP_QUEUE_DB_PATH`` set) is enforced upstream by
    ``_is_tier_available`` — orchestrator silently drops the tier when
    unset, so this handler can always emit it.
    """

    def prefix_tiers(self, url: str) -> list[TierName]:
        return ["kp_queue_cache"]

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
