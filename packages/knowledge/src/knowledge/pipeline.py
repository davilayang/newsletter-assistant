# src/knowledge/pipeline.py
# Daily scraping pipeline: Gmail → parser → store → (optional) vector index.
#
# Supports all registered newsletter sources. Medium articles get tiered
# fetching; other newsletters store full email content as markdown.

from __future__ import annotations

import logging
import sys

from datetime import date
from pathlib import Path
from typing import Callable

import yaml

from core.gmail import ops as gmail_ops

from knowledge import store, vector_store
from knowledge.fetcher import fetch_articles
from knowledge.fetcher.headless_browser import check_auth_state
from knowledge.fetcher.jina import fetch as jina_fetch
from knowledge.parsers.boring_cashcow import parse_cashcow_html
from knowledge.parsers.medium import Article, parse_medium_newsletter
from knowledge.parsers.the_batch import extract_web_view_url, parse_the_batch_html

logger = logging.getLogger(__name__)

_NEWSLETTERS_PATH = Path(__file__).parents[4] / "config" / "newsletters.yaml"
MAX_EMAILS = 10

# Source registry: maps source_key → config.
# "type" determines the pipeline branch; "parser" is the parse function.
SOURCES: dict[str, dict] = {
    "medium": {
        "type": "medium_articles",
        "parser": parse_medium_newsletter,
    },
    "the_batch": {
        "type": "newsletter_email",
        "parser": parse_the_batch_html,
    },
    "boring_cashcow": {
        "type": "newsletter_email",
        "parser": parse_cashcow_html,
    },
}


def _load_newsletters() -> dict[str, dict]:
    with _NEWSLETTERS_PATH.open() as f:
        return yaml.safe_load(f)


def run(newsletter_date: date | None = None) -> None:
    """Idempotent pipeline run. Processes all registered newsletter sources."""
    if newsletter_date is None:
        newsletter_date = date.today()

    logger.info("Pipeline starting for date %s", newsletter_date)

    config = _load_newsletters()
    active_sources = [k for k in config if k in SOURCES or config[k].get("is_medium")]
    run_id = store.open_pipeline_run(newsletter_date, active_sources)

    articles_new = 0
    newsletters_new = 0

    try:
        # Pre-flight: check Medium auth state once before any browser use
        check_auth_state()

        for key, cfg in config.items():
            source = SOURCES.get(key)
            # Backward compat: treat is_medium entries as "medium" source
            if source is None and cfg.get("is_medium"):
                source = SOURCES["medium"]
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

                if source["type"] == "medium_articles":
                    n = _process_medium_email(
                        html, source_key, newsletter_date, max_articles
                    )
                    articles_new += n
                    newsletters_new += 1
                elif source["type"] == "newsletter_email":
                    _process_newsletter_email(
                        html, source_key, newsletter_date, source["parser"]
                    )
                    newsletters_new += 1

                store.mark_processed(message_id, source_key)
                logger.info("    Message %s marked as processed.", message_id)

        store.close_pipeline_run(
            run_id,
            "success",
            articles_new=articles_new,
            newsletters_new=newsletters_new,
        )
        logger.info("Pipeline complete.")

    except Exception as exc:
        store.close_pipeline_run(run_id, "failed", error=str(exc))
        raise


def _process_medium_email(
    html: str, source_key: str, newsletter_date: date, max_articles: int
) -> int:
    """Parse and fetch Medium articles from one email. Returns count of new articles."""
    articles = parse_medium_newsletter(html)
    logger.info("    Parsed %d article(s).", len(articles))

    # Store the email content as a newsletter record
    content_md = _articles_to_markdown(articles)
    store.upsert_newsletter(
        source_key=source_key,
        newsletter_date=newsletter_date,
        subject="Medium Daily Digest",
        content_md=content_md,
    )

    articles_to_fetch = []
    for article in articles[:max_articles]:
        existing = store.get_medium_article_by_url(article.url)
        if existing and len(existing.raw_markdown) >= 500:
            logger.info(
                "    Cached:  %s (%d chars)", article.url, len(existing.raw_markdown)
            )
            continue
        logger.info("    Queued:  %s", article.url)
        articles_to_fetch.append(article)

    urls_to_fetch = [a.url for a in articles_to_fetch]
    article_contents = fetch_articles(urls_to_fetch) if urls_to_fetch else {}

    count = 0
    for article in articles[:max_articles]:
        content = article_contents.get(article.url, "")

        if not content:
            existing = store.get_medium_article_by_url(article.url)
            if existing and len(existing.raw_markdown) >= 500:
                continue
            content = article.snippet
            scrape_status = "snippet_only"
            logger.warning("    Snippet-only: %s (%d chars)", article.url, len(content))
        else:
            scrape_status = "full"

        store.upsert_medium_article(
            url=article.url,
            title=article.title,
            author=article.author,
            newsletter_date=newsletter_date,
            raw_markdown=content,
            scrape_status=scrape_status,
        )
        count += 1

    return count


def _articles_to_markdown(articles: list[Article]) -> str:
    """Format parsed Medium articles as a markdown listing."""
    lines: list[str] = []
    for i, a in enumerate(articles, 1):
        lines.append(f"{i}. [{a.title}]({a.url})")
        if a.snippet:
            lines.append(f"   {a.snippet[:200]}")
    return "\n".join(lines)


def _process_newsletter_email(
    html: str,
    source_key: str,
    newsletter_date: date,
    parser: Callable[[str], str],
) -> None:
    """Parse and store a newsletter email as full markdown content."""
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

    store.upsert_newsletter(
        source_key=source_key,
        newsletter_date=newsletter_date,
        subject=f"{source_key} - {newsletter_date.isoformat()}",
        content_md=content_md,
    )


# ---------------------------------------------------------------------------
# Manual vector store controls
# ---------------------------------------------------------------------------


def set_article_vector_status(url: str, status: str) -> None:
    """Manually set vector_status for one Medium article."""
    store.set_medium_vector_status(url, status)
    logger.info("Set vector_status=%r for %s", status, url)


def index_ready() -> None:
    """Index all Medium articles with vector_status='ready' into the vector store."""
    articles = store.get_medium_articles(vector_status="ready")
    logger.info("Indexing %d ready article(s) into vector store.", len(articles))
    for article in articles:
        vector_store.upsert_article(
            url=article.url,
            raw_markdown=article.raw_markdown,
            metadata={
                "title": article.title,
                "author": article.author,
                "newsletter_date": article.newsletter_date.isoformat()
                if article.newsletter_date
                else "",
            },
        )
        store.set_medium_vector_status(article.url, "indexed")
        logger.info("  Indexed: %s", article.url)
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
