# src/knowledge/pipeline.py
# Daily scraping pipeline: Gmail → parser → store → (optional) vector index.
#
# Supports all registered newsletter sources. Listing-based newsletters (Medium)
# get tiered fetching; content newsletters store full email content as markdown.

import logging
import sys

from datetime import date, datetime
from pathlib import Path
from typing import Callable

import yaml

from core.gmail import ops as gmail_ops

from knowledge import store, vector_store
from knowledge.fetcher import fetch_and_cache
from knowledge.fetcher.jina import fetch as jina_fetch
from knowledge.parsers.boring_cashcow import parse_cashcow_html
from knowledge.parsers.medium import Listing, parse_medium_newsletter
from knowledge.parsers.the_batch import extract_web_view_url, parse_the_batch_html

logger = logging.getLogger(__name__)

_NEWSLETTERS_PATH = Path(__file__).parents[4] / "config" / "newsletters.yaml"
MAX_EMAILS = 10

# Source registry: maps source_key → config.
# "type" determines the pipeline branch; "parser" is the parse function.
SOURCES: dict[str, dict] = {
    "medium": {
        "type": "listing_based",
        "parser": parse_medium_newsletter,
    },
    "the_batch": {
        "type": "content_email",
        "parser": parse_the_batch_html,
    },
    "boring_cash_cow": {
        "type": "content_email",
        "parser": parse_cashcow_html,
    },
}


def _load_newsletters() -> dict[str, dict]:
    with _NEWSLETTERS_PATH.open() as f:
        return yaml.safe_load(f)


def _get_email_date(message_id: str) -> date | None:
    """Extract the received date from a Gmail message."""
    msg = gmail_ops.get_message_content(message_id)
    received_at = msg.get("received_at", "")
    if not received_at:
        return None
    try:
        return datetime.strptime(received_at, "%a %d %b %Y %H:%M UTC").date()
    except ValueError:
        return None


def run(newsletter_date: date | None = None) -> None:
    """Idempotent pipeline run. Processes all registered newsletter sources."""
    if newsletter_date is None:
        newsletter_date = date.today()

    logger.info("Pipeline starting for date %s", newsletter_date)

    config = _load_newsletters()
    active_sources = [k for k in config if k in SOURCES]
    run_id = store.open_pipeline_run(newsletter_date, active_sources)

    contents_new = 0
    newsletters_new = 0

    try:
        for key, cfg in config.items():
            source = SOURCES.get(key)
            if source is None:
                continue

            label = cfg.get("label", key)
            logger.info("Querying Gmail for: %s", label)

            base_query = cfg["query"]
            query = f"{base_query} newer_than:30d"
            max_articles = cfg.get("max_articles", 5)

            emails = gmail_ops.list_messages(max_results=MAX_EMAILS, query=query)
            if not emails:
                logger.info("  No emails found for %s.", label)
                continue

            logger.info("  Found %d email(s) to process.", len(emails))

            for email_meta in emails:
                message_id = email_meta["id"]
                source_key = key if key in SOURCES else "medium"

                if store.is_processed(message_id, source_key):
                    logger.info(
                        "  Message %s already processed — skipping.", message_id
                    )
                    continue

                logger.info("  Processing message %s …", message_id)

                html = gmail_ops.get_message_html_body(message_id)
                if not html:
                    logger.warning(
                        "  Message %s had no HTML body — marking processed.",
                        message_id,
                    )
                    store.mark_processed(message_id, source_key, error="no_html_body")
                    continue

                # Use the email's received date, not today's date
                email_date = _get_email_date(message_id) or newsletter_date

                if source["type"] == "listing_based":
                    n = _process_listing_email(
                        html,
                        source_key,
                        email_date,
                        max_articles,
                        gmail_message_id=message_id,
                    )
                    contents_new += n
                    newsletters_new += 1
                elif source["type"] == "content_email":
                    _process_content_email(
                        html,
                        source_key,
                        email_date,
                        source["parser"],
                        gmail_message_id=message_id,
                    )
                    newsletters_new += 1

                store.mark_processed(message_id, source_key)
                logger.info("    Message %s marked as processed.", message_id)

        store.close_pipeline_run(
            run_id,
            "success",
            articles_new=contents_new,
            newsletters_new=newsletters_new,
        )
        logger.info("Pipeline complete.")

    except Exception as exc:
        store.close_pipeline_run(run_id, "failed", error=str(exc))
        raise


def _process_listing_email(
    html: str,
    source_key: str,
    newsletter_date: date,
    max_articles: int,
    gmail_message_id: str | None = None,
) -> int:
    """Parse and fetch content from a listing-based newsletter email. Returns count of new content items."""
    listings = parse_medium_newsletter(html)
    logger.info("    Parsed %d listing(s).", len(listings))

    # Store the email with listings as newsletter record
    content_md = _listings_to_markdown(listings)
    newsletter_id = store.upsert_newsletter(
        source_key=source_key,
        newsletter_date=newsletter_date,
        subject="Medium Daily Digest",
        content_md=content_md,
        gmail_message_id=gmail_message_id,
    )

    listings_to_fetch = []
    for listing in listings[:max_articles]:
        content_id = store.make_content_id(source_key, listing.url)
        existing = store.get_content_by_id(content_id)
        if existing and len(existing.content_md) >= 500:
            logger.info(
                "    Cached:  %s (%d chars)", listing.url, len(existing.content_md)
            )
            continue
        logger.info("    Queued:  %s", listing.url)
        listings_to_fetch.append(listing)

    fetched_contents: dict[str, str] = {}
    for listing in listings_to_fetch:
        fetched_contents[listing.url] = fetch_and_cache(
            listing.url,
            title=listing.title,
            author=listing.author,
            content_date=newsletter_date,
            newsletter_id=newsletter_id,
            source_key=source_key,
        )

    count = 0
    for listing in listings[:max_articles]:
        content = fetched_contents.get(listing.url, "")

        if not content:
            # fetch_and_cache already recorded the failed attempt;
            # fall back to snippet only if no substantial content exists.
            content_id = store.make_content_id(source_key, listing.url)
            existing = store.get_content_by_id(content_id)
            if existing and len(existing.content_md) >= 500:
                count += 1
                continue
            store.upsert_content_result(
                content_id=content_id,
                source_key=source_key,
                content_md=listing.snippet,
                scrape_status="snippet_only",
                newsletter_id=newsletter_id,
                content_date=newsletter_date,
                title=listing.title,
                author=listing.author,
                url=listing.url,
            )
            logger.warning(
                "    Snippet-only: %s (%d chars)", listing.url, len(listing.snippet)
            )
        # else: fetch_and_cache already persisted the full content

        count += 1

    return count


def _listings_to_markdown(listings: list[Listing]) -> str:
    """Format parsed listings as a markdown index."""
    lines: list[str] = []
    for i, item in enumerate(listings, 1):
        lines.append(f"{i}. [{item.title}]({item.url})")
        if item.snippet:
            lines.append(f"   {item.snippet[:200]}")
    return "\n".join(lines)


def _process_content_email(
    html: str,
    source_key: str,
    newsletter_date: date,
    parser: Callable[[str], str],
    gmail_message_id: str | None = None,
) -> None:
    """Parse and store a content newsletter email as full markdown."""
    # For The Batch: try fetching from web view URL via Jina first
    content_md = ""
    if source_key == "the_batch":
        web_url = extract_web_view_url(html)
        if web_url:
            logger.info("    Found web view URL, fetching via Jina: %s", web_url)
            content_md = jina_fetch(web_url)
            if content_md:
                logger.info("    Jina fetch successful (%d chars).", len(content_md))

    # Fall back to email HTML parsing
    if not content_md:
        content_md = parser(html)

    if not content_md:
        logger.warning("    No content parsed for %s.", source_key)
        return

    # Store in newsletters table
    newsletter_id = store.upsert_newsletter(
        source_key=source_key,
        newsletter_date=newsletter_date,
        subject=f"{source_key} - {newsletter_date.isoformat()}",
        content_md=content_md,
        gmail_message_id=gmail_message_id,
    )

    # Also store in contents table (intentional duplication for uniform vector indexing)
    content_id = store.make_content_id(source_key, newsletter_date.isoformat())
    store.upsert_content_result(
        content_id=content_id,
        newsletter_id=newsletter_id,
        source_key=source_key,
        content_date=newsletter_date,
        title=f"{source_key} - {newsletter_date.isoformat()}",
        content_md=content_md,
        scrape_status="full",
    )


# ---------------------------------------------------------------------------
# Manual vector store controls
# ---------------------------------------------------------------------------


def set_content_vector_status(content_id: str, status: str) -> None:
    """Manually set vector_status for one content item."""
    store.set_vector_status(content_id, status)
    logger.info("Set vector_status=%r for %s", status, content_id)


def index_ready() -> None:
    """Index all content items with vector_status='ready' into the vector store."""
    items = store.get_contents(vector_status="ready")
    logger.info("Indexing %d ready content item(s) into vector store.", len(items))
    for item in items:
        meta: dict = {
            "title": item.title,
            "author": item.author,
            "content_date": item.content_date.isoformat() if item.content_date else "",
        }
        if item.url:
            meta["url"] = item.url
        vector_store.upsert_content(
            content_id=item.content_id,
            content_md=item.content_md,
            metadata=meta,
        )
        store.set_vector_status(item.content_id, "indexed")
        logger.info("  Indexed: %s", item.content_id)
    logger.info("Done.")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if len(sys.argv) > 1 and sys.argv[1] == "index":
        index_ready()
    else:
        run()
