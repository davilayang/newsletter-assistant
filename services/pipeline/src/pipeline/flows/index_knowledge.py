# Prefect flow: Index documents from raw_store → ChromaDB knowledge store.
#
# Reads content items from SQLite (vector_status in pending/ready),
# chunks them with markdown-aware splitting, embeds, and upserts into ChromaDB.
# Produces a Prefect markdown artifact summarising what was indexed.

from __future__ import annotations

import logging

from dataclasses import dataclass
from datetime import date

from knowledge import store, vector_store
from knowledge.store import ContentRow
from prefect import flow, task
from prefect.artifacts import create_markdown_artifact, create_table_artifact

from pipeline.chunking import Chunk, chunk_markdown

logger = logging.getLogger(__name__)


@dataclass
class IndexResult:
    content_id: str
    title: str
    source_key: str
    num_chunks: int
    status: str  # "indexed" or "error"
    error: str | None = None


# ── Tasks ────────────────────────────────────────────────────────────────────


@task(
    name="fetch-pending-contents",
    description="Query raw_store for contents awaiting vector indexing",
    retries=2,
    retry_delay_seconds=5,
)
def fetch_pending_contents(
    statuses: list[str] | None = None,
    source_key: str | None = None,
    since: date | None = None,
) -> list[ContentRow]:
    """Fetch content items from raw_store that need indexing."""
    if statuses is None:
        statuses = ["pending", "ready"]

    all_items: list[ContentRow] = []
    for status in statuses:
        items = store.get_contents(
            vector_status=status,
            source_key=source_key,
            since=since,
        )
        all_items.extend(items)

    logger.info(
        "Found %d content items to index (statuses=%s)", len(all_items), statuses
    )
    return all_items


@task(
    name="chunk-content",
    description="Chunk a single content item using markdown-aware splitting",
)
def chunk_content(item: ContentRow) -> list[Chunk]:
    """Apply markdown-aware chunking to a single content item."""
    if not item.content_md or len(item.content_md.strip()) < 50:
        logger.warning(
            "Skipping %s — content too short (%d chars)",
            item.content_id,
            len(item.content_md),
        )
        return []

    chunks = chunk_markdown(item.content_md)
    logger.info(
        "Chunked %s → %d chunks (%d chars)",
        item.content_id,
        len(chunks),
        len(item.content_md),
    )
    return chunks


@task(
    name="embed-and-upsert",
    description="Embed chunks and upsert into ChromaDB",
    retries=2,
    retry_delay_seconds=10,
)
def embed_and_upsert(item: ContentRow, chunks: list[Chunk]) -> IndexResult:
    """Embed chunked content and upsert into the ChromaDB vector store."""
    if not chunks:
        store.set_vector_status(item.content_id, "skip")
        return IndexResult(
            content_id=item.content_id,
            title=item.title,
            source_key=item.source_key,
            num_chunks=0,
            status="skip",
        )

    try:
        metadata: dict = {
            "title": item.title,
            "author": item.author,
            "content_date": item.content_date.isoformat() if item.content_date else "",
        }
        if item.url:
            metadata["url"] = item.url

        collection = vector_store._get_collection()

        # Delete any pre-existing chunks for this content_id
        existing = collection.get(where={"content_id": item.content_id})
        if existing["ids"]:
            collection.delete(ids=existing["ids"])

        # Prepare chunk data
        ids = [f"{item.content_id}::chunk{c.index}" for c in chunks]
        documents = [c.text for c in chunks]
        metadatas = [
            {
                **metadata,
                "content_id": item.content_id,
                "chunk_index": c.index,
                "heading": c.heading,
            }
            for c in chunks
        ]

        collection.upsert(ids=ids, documents=documents, metadatas=metadatas)  # type: ignore[arg-type]

        store.set_vector_status(item.content_id, "indexed")

        return IndexResult(
            content_id=item.content_id,
            title=item.title,
            source_key=item.source_key,
            num_chunks=len(chunks),
            status="indexed",
        )

    except Exception as exc:
        logger.error("Failed to index %s: %s", item.content_id, exc)
        return IndexResult(
            content_id=item.content_id,
            title=item.title,
            source_key=item.source_key,
            num_chunks=0,
            status="error",
            error=str(exc),
        )


@task(
    name="create-index-report",
    description="Create a Prefect artifact summarising the indexing run",
)
def create_index_report(results: list[IndexResult]) -> dict:
    """Produce summary artifacts for the Prefect UI."""
    indexed = [r for r in results if r.status == "indexed"]
    skipped = [r for r in results if r.status == "skip"]
    errors = [r for r in results if r.status == "error"]
    total_chunks = sum(r.num_chunks for r in indexed)

    # Table artifact — one row per indexed item
    if indexed:
        table_data = [
            {
                "content_id": r.content_id,
                "title": r.title[:60],
                "source": r.source_key,
                "chunks": r.num_chunks,
            }
            for r in indexed
        ]
        create_table_artifact(
            key="index-knowledge-details",
            table=table_data,
            description="Content items indexed in this run",
        )

    # Markdown summary artifact
    summary_lines = [
        f"**Indexed:** {len(indexed)} items ({total_chunks} chunks)",
        f"**Skipped:** {len(skipped)} items (content too short)",
        f"**Errors:** {len(errors)} items",
    ]
    if errors:
        summary_lines.append("\n### Errors")
        for r in errors:
            summary_lines.append(f"- `{r.content_id}`: {r.error}")

    create_markdown_artifact(
        key="index-knowledge-summary",
        markdown="\n".join(summary_lines),
        description="Knowledge indexing run summary",
    )

    summary = {
        "indexed": len(indexed),
        "skipped": len(skipped),
        "errors": len(errors),
        "total_chunks": total_chunks,
    }
    logger.info("Index report: %s", summary)
    return summary


# ── Flow ─────────────────────────────────────────────────────────────────────


@flow(
    name="index-knowledge",
    description=(
        "Index content from raw_store (SQLite) into the ChromaDB knowledge store. "
        "Uses markdown-aware chunking that respects heading boundaries."
    ),
    retries=0,
)
def index_knowledge(
    source_key: str | None = None,
    since: date | None = None,
    statuses: list[str] | None = None,
) -> dict:
    """Main flow: fetch pending content → chunk → embed → upsert → report.

    Args:
        source_key: Filter by newsletter source (e.g. "medium", "the_batch").
        since: Only index content from this date onward.
        statuses: Vector statuses to process (default: ["pending", "ready"]).
    """
    items = fetch_pending_contents(
        statuses=statuses,
        source_key=source_key,
        since=since,
    )

    if not items:
        logger.info("No content items to index.")
        create_markdown_artifact(
            key="index-knowledge-summary",
            markdown="**No content items to index.** All items are already indexed or skipped.",
            description="Knowledge indexing run summary",
        )
        return {"indexed": 0, "skipped": 0, "errors": 0, "total_chunks": 0}

    results: list[IndexResult] = []
    for item in items:
        chunks = chunk_content(item)
        result = embed_and_upsert(item, chunks)
        results.append(result)

    return create_index_report(results)
