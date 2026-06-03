# agent/subscriptions/_handlers.py
# Per-source-type hooks the subscription tool layer calls uniformly so it
# stays free of `if cfg["type"] == X` branches. See `SourceHandler` below
# for the three-hook contract; register new sources in `_HANDLERS`.

from typing import Protocol

from core.config_loaders import TierName
from knowledge.fetcher.kp_queue import (
    KpExtractionArtifacts,
    load_kp_extraction_artifacts_by_page_id,
)

from agent.subscriptions.from_kp_queue import mark_consumed


class SourceHandler(Protocol):
    """Three-surface contract every per-source handler implements.

    ``url`` lets URL-pattern handlers route (e.g. ``prefix_tiers``);
    ``content_id`` is the row's stable identity — for kp_queue this
    encodes the Notion ``page_id`` so handlers can hit kp's queue.db
    via PK lookup instead of URL scan. ``post_fetch`` runs only after
    a non-empty content body has been returned by the orchestrator —
    the tool layer guards on that before calling.

    ``extract_override`` returns precomputed extraction artifacts when the
    source already has them (kp_queue surfaces kp's three-call outputs);
    the tool layer persists the TopicCard to `raw_store.topic_attrs` and
    publishes the Followups questions as frontend chips before returning
    the markdown to the agent — same downstream wiring as the sub-agent
    extraction path. Returning None means "no precomputed extraction;
    run NA's own sub-agent extract".
    """

    def prefix_tiers(self, url: str) -> list[TierName]:
        ...

    def extract_override(
        self, content_id: str, url: str, content: str
    ) -> KpExtractionArtifacts | None:
        ...

    def post_fetch(self, content_id: str, url: str) -> None:
        ...


class _NoopHandler:
    def prefix_tiers(self, url: str) -> list[TierName]:
        return []

    def extract_override(
        self, content_id: str, url: str, content: str
    ) -> KpExtractionArtifacts | None:
        return None

    def post_fetch(self, content_id: str, url: str) -> None:
        return None


def _kp_queue_page_id(content_id: str) -> str | None:
    """Extract the Notion ``page_id`` from a ``kp_queue::<page_id>`` content_id.

    Returns None on shape mismatch — legacy URL-embedded content_ids
    written before the page_id-keyed switch would yield "http..." which
    is invalid as a queue.db PK; treat as unknown.
    """
    prefix = "kp_queue::"
    if not content_id.startswith(prefix):
        return None
    page_id = content_id[len(prefix) :]
    # Notion page_ids are 36-char UUIDs; URL-embedded legacy values
    # start with "http" and are much longer.
    if len(page_id) != 36 or page_id.startswith("http"):
        return None
    return page_id


class _KpQueueHandler:
    """kp_queue: prepend the ``kp_queue_cache`` tier, surface kp's
    Topic Card in place of NA's sub-agent extract, and flip Notion
    ``Consumed=true`` post-drilldown. Tier-availability gating means
    this handler can always emit ``kp_queue_cache`` — orchestrator
    drops it when ``SIBLING_DATA_DIR`` is unset.

    ``extract_override`` and ``post_fetch`` use the page_id encoded in
    ``content_id`` for indexed PK lookups against kp's queue.db, skipping
    the URL OR canonical_url full-table scan and the separate URL→page_id
    roundtrip that the URL-keyed era required.
    """

    def prefix_tiers(self, url: str) -> list[TierName]:
        return ["kp_queue_cache"]

    def extract_override(
        self, content_id: str, url: str, content: str
    ) -> KpExtractionArtifacts | None:
        page_id = _kp_queue_page_id(content_id)
        if page_id is None:
            return None
        return load_kp_extraction_artifacts_by_page_id(page_id)

    def post_fetch(self, content_id: str, url: str) -> None:
        page_id = _kp_queue_page_id(content_id)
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
