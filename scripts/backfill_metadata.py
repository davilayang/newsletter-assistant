#!/usr/bin/env python3
"""Backfill title/author/content_date for fully-fetched content rows that are missing them.

Targets rows where scrape_status='full' and at least one of (title, author,
content_date) is empty/null. Rows without a URL are skipped — there is nothing
to fetch metadata from.

Strategy per URL kind
---------------------
- Medium (jina tier first, OG fallback): run jina.fetch → take metadata if
  present, otherwise call _fetch_medium_og_metadata for the OG head tags.
- Everything else: run jina.fetch — it parses the prelude block that includes
  title and publication date.

Only fields that are currently missing are written back; existing values are
never overwritten.

Usage
-----
    uv run python scripts/backfill_metadata.py          # dry-run — print what would change
    uv run python scripts/backfill_metadata.py --apply  # write changes to DB

Options
    --apply     Write updates to DB (default: dry-run)
    --source    Only process rows with this source_key (repeatable)
    --limit N   Stop after N rows are processed (for testing)
"""

import argparse
import sqlite3
import sys
import time

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from core.config import settings
from knowledge import store
from knowledge.fetcher import jina
from knowledge.fetcher.rapid_api import _fetch_medium_og_metadata, _parse_medium_date

DB_PATH: Path = settings.paths.raw_store_db

_MEDIUM_HOSTS = {"medium.com", "levelup.gitconnected.com", "towardsdatascience.com"}


def _is_medium_url(url: str) -> bool:
    from urllib.parse import urlparse

    host = urlparse(url).netloc.lstrip("www.")
    return host in _MEDIUM_HOSTS


@dataclass
class _Patch:
    content_id: str
    url: str
    title: str | None
    author: str | None
    content_date: date | None

    def is_empty(self) -> bool:
        return self.title is None and self.author is None and self.content_date is None

    def summary(self) -> str:
        parts = []
        if self.title is not None:
            parts.append(f"title={self.title!r}")
        if self.author is not None:
            parts.append(f"author={self.author!r}")
        if self.content_date is not None:
            parts.append(f"content_date={self.content_date}")
        return ", ".join(parts) if parts else "nothing"


def _fetch_metadata(row: store.ContentRow) -> _Patch:
    """Try to fetch missing metadata for ``row``. Returns a _Patch with only
    the fields that were missing AND successfully resolved."""
    url = row.url or ""
    need_title = not row.title
    need_author = not row.author
    need_date = row.content_date is None

    patch_title: str | None = None
    patch_author: str | None = None
    patch_date: date | None = None

    # Step 1: try jina (free, parses prelude for title + published_time)
    if need_title or need_date:
        try:
            result = jina.fetch(url)
            if result.content and not result.error:
                if need_title and result.title:
                    patch_title = result.title
                    need_title = False
                if need_date and result.content_date:
                    patch_date = result.content_date
                    need_date = False
        except Exception as exc:
            print(f"  jina error for {url}: {exc}", file=sys.stderr)

    # Step 2: for Medium, fetch OG tags (free, works even for paywalled pages)
    if _is_medium_url(url) and (need_title or need_author or need_date):
        try:
            og_title, og_author, og_pub = _fetch_medium_og_metadata(url)
            if need_title and og_title:
                patch_title = og_title
                need_title = False  # noqa: F841
            if need_author and og_author:
                patch_author = og_author
                need_author = False  # noqa: F841
            if need_date and og_pub:
                d = _parse_medium_date(og_pub)
                if d:
                    patch_date = d
                    need_date = False  # noqa: F841
        except Exception as exc:
            print(f"  OG error for {url}: {exc}", file=sys.stderr)

    return _Patch(
        content_id=row.content_id,
        url=url,
        title=patch_title,
        author=patch_author,
        content_date=patch_date,
    )


def _candidates(
    source_keys: list[str] | None,
    db_path: Path,
) -> list[store.ContentRow]:
    """Return fully-fetched rows that are missing at least one metadata field."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        clauses = [
            "scrape_status = 'full'",
            "url IS NOT NULL AND url != ''",
            "(title = '' OR author = '' OR content_date IS NULL)",
        ]
        params: list[str] = []
        if source_keys:
            placeholders = ",".join("?" * len(source_keys))
            clauses.append(f"source_key IN ({placeholders})")
            params.extend(source_keys)
        where = " AND ".join(clauses)
        rows = conn.execute(
            f"SELECT * FROM contents WHERE {where} ORDER BY stored_at DESC",
            params,
        ).fetchall()

    # Re-use the private deserialiser from store
    # pylint: disable=protected-access
    return [store._row_to_content(r) for r in rows]  # type: ignore[attr-defined]


def run(
    apply: bool,
    source_keys: list[str] | None,
    limit: int | None,
    db_path: Path = DB_PATH,
) -> None:
    if not db_path.exists():
        print(f"Database not found at {db_path}")
        return

    candidates = _candidates(source_keys, db_path)
    if limit is not None:
        candidates = candidates[:limit]

    print(
        f"Found {len(candidates)} rows missing metadata"
        + (f" (capped at {limit})" if limit else "")
        + (" — dry-run" if not apply else " — applying")
    )
    if not candidates:
        return

    updated = skipped = errored = 0
    for i, row in enumerate(candidates, 1):
        url = row.url or ""
        print(f"[{i}/{len(candidates)}] {row.content_id}  ({url[:80]})")
        try:
            patch = _fetch_metadata(row)
        except Exception as exc:
            print(f"  ERROR: {exc}", file=sys.stderr)
            errored += 1
            continue

        if patch.is_empty():
            print("  → nothing found")
            skipped += 1
        else:
            print(f"  → {patch.summary()}")
            if apply:
                store.update_content_metadata(
                    patch.content_id,
                    title=patch.title,
                    author=patch.author,
                    content_date=patch.content_date,
                    db_path=db_path,
                )
            updated += 1

        # Polite rate-limit between rows
        if i < len(candidates):
            time.sleep(0.5)

    print(
        f"\nDone — {updated} updated, {skipped} no-data, {errored} errors"
        + (" (dry-run)" if not apply else "")
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="Write changes to DB (default: dry-run)"
    )
    parser.add_argument(
        "--source",
        action="append",
        dest="source_keys",
        metavar="KEY",
        help="Filter to this source_key (repeatable)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Process at most N rows",
    )
    args = parser.parse_args()

    run(apply=args.apply, source_keys=args.source_keys, limit=args.limit)


if __name__ == "__main__":
    main()
