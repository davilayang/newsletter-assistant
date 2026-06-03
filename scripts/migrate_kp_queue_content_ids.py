#!/usr/bin/env python3
"""One-time migration: rewrite kp_queue content_ids from URL-embedded to
Notion page_id form.

Before:  kp_queue::https://www.youtube.com/watch?v=abc   (60-100 chars)
After:   kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd  (36-char UUID)

Each URL-keyed row is rewritten to use its notion_page_id (looked up from
kp's queue.db). Empty-content stubs from before the switch are dropped
outright — they'll re-create on the next listing turn. Orphan URLs (no
matching kp row) stay as-is and are reported.

Run from project root:
    SIBLING_DATA_DIR=/path/to/kp/data uv run python scripts/migrate_kp_queue_content_ids.py
    SIBLING_DATA_DIR=/path/to/kp/data uv run python scripts/migrate_kp_queue_content_ids.py --apply

Default is dry-run. Add ``--apply`` to write. Safe to re-run — each row is
idempotent (already-page-id-keyed rows are skipped).
"""

import argparse
import shutil
import sqlite3
import sys

from datetime import datetime, timezone
from pathlib import Path

from core.config import settings

RAW_STORE: Path = settings.paths.raw_store_db


def _kp_queue_db_path() -> Path | None:
    p = settings.kp_queue_db_path
    return Path(p) if p else None


def _lookup_page_id(kp_conn: sqlite3.Connection, url: str) -> str | None:
    row = kp_conn.execute(
        "SELECT notion_page_id FROM queue_items WHERE url = ? OR canonical_url = ? LIMIT 1",
        (url, url),
    ).fetchone()
    return row[0] if row else None


def migrate(apply: bool = False) -> int:
    if not RAW_STORE.exists():
        print(f"raw_store.db not found at {RAW_STORE}")
        return 1
    kp_path = _kp_queue_db_path()
    if kp_path is None or not kp_path.exists():
        print(
            "kp queue.db not reachable — set SIBLING_DATA_DIR to kp's data/ "
            "directory (containing queue.db)."
        )
        return 1

    if apply:
        backup = RAW_STORE.with_suffix(
            f".db.bak-{datetime.now(tz=timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        )
        shutil.copy2(RAW_STORE, backup)
        print(f"Backup: {backup}")

    conn = sqlite3.connect(RAW_STORE)
    conn.row_factory = sqlite3.Row
    kp_conn = sqlite3.connect(f"file:{kp_path}?mode=ro&immutable=1", uri=True)
    kp_conn.row_factory = sqlite3.Row

    rows = conn.execute(
        "SELECT content_id, url, content_md FROM contents "
        "WHERE source_key = 'kp_queue' AND content_id LIKE 'kp_queue::http%'"
    ).fetchall()

    print(f"Found {len(rows)} URL-keyed kp_queue rows to migrate.")
    stats = {"renamed": 0, "merged": 0, "dropped_stub": 0, "orphan": 0}

    for row in rows:
        old_id = row["content_id"]
        url = row["url"]
        content_md = row["content_md"] or ""
        page_id = _lookup_page_id(kp_conn, url)
        if not page_id:
            print(f"  ORPHAN  {old_id[:80]} — no kp page_id for {url!r}")
            stats["orphan"] += 1
            continue
        new_id = f"kp_queue::{page_id}"

        # Drop empty stubs outright — they're functionally dead, will be
        # re-upserted on the next listing turn.
        if not content_md:
            print(f"  DROP    {old_id[:80]} — empty stub")
            if apply:
                conn.execute("DELETE FROM contents WHERE content_id = ?", (old_id,))
            stats["dropped_stub"] += 1
            continue

        existing = conn.execute(
            "SELECT content_md FROM contents WHERE content_id = ?", (new_id,)
        ).fetchone()
        if existing is None:
            # No UUID counterpart — rename in place (PK update).
            print(f"  RENAME  {old_id[:50]}… → kp_queue::{page_id}")
            if apply:
                conn.execute(
                    "UPDATE contents SET content_id = ? WHERE content_id = ?",
                    (new_id, old_id),
                )
            stats["renamed"] += 1
        else:
            # UUID stub exists (from a recent listing). Merge content into
            # it, then drop the URL-keyed row.
            print(f"  MERGE   {old_id[:50]}… → existing {new_id}")
            if apply:
                conn.execute(
                    """
                    UPDATE contents
                       SET content_md = (SELECT content_md FROM contents WHERE content_id = ?),
                           title = COALESCE(NULLIF((SELECT title FROM contents WHERE content_id = ?), ''), title),
                           author = COALESCE(NULLIF((SELECT author FROM contents WHERE content_id = ?), ''), author),
                           fetch_tier = COALESCE(NULLIF((SELECT fetch_tier FROM contents WHERE content_id = ?), ''), fetch_tier),
                           scrape_status = (SELECT scrape_status FROM contents WHERE content_id = ?),
                           last_accessed_at = CURRENT_TIMESTAMP
                     WHERE content_id = ?
                    """,
                    (old_id, old_id, old_id, old_id, old_id, new_id),
                )
                conn.execute("DELETE FROM contents WHERE content_id = ?", (old_id,))
            stats["merged"] += 1

    if apply:
        conn.commit()
    conn.close()
    kp_conn.close()

    print()
    print(f"Summary: renamed={stats['renamed']}  merged={stats['merged']}  "
          f"dropped_stub={stats['dropped_stub']}  orphan={stats['orphan']}")
    if not apply:
        print("(dry-run — pass --apply to write)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write changes (default: dry-run)")
    args = parser.parse_args()
    return migrate(apply=args.apply)


if __name__ == "__main__":
    sys.exit(main())
