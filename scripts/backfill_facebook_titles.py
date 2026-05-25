#!/usr/bin/env python3
"""One-off backfill: copy topic_attrs.title → contents.title for Facebook rows
whose contents.title still holds the bogus poster-name fallback.

Targets rows where source_key='facebook' AND contents.title = contents.author
(the duplicate-author-as-title signature of the old fetcher fallback) AND a
currently-valid topic_attrs.title row exists for the same content_id. Scoped
to FB only by intent — a corpus-wide title=author sweep would destructively
overwrite legitimate cases (people-centric content, manually-edited rows).

Idempotent within the scoped cohort — re-running is a no-op.

Usage
-----
    uv run python scripts/backfill_facebook_titles.py          # dry-run
    uv run python scripts/backfill_facebook_titles.py --apply  # commit
"""

import argparse
import sqlite3

from pathlib import Path

from core.config import settings

DB_PATH: Path = settings.paths.raw_store_db

_QUERY = """
SELECT c.content_id, c.title AS old_title, t.value AS new_title
FROM contents AS c
JOIN topic_attrs AS t ON t.content_id = c.content_id
WHERE c.source_key = 'facebook'
  AND c.title = c.author
  AND c.title != ''
  AND t.attribute = 'title'
  AND t.valid_to IS NULL
  AND t.value != c.title
"""


def run(apply: bool, db_path: Path = DB_PATH) -> None:
    if not db_path.exists():
        print(f"Database not found at {db_path}")
        return

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(_QUERY).fetchall()

        print(
            f"Found {len(rows)} Facebook row(s) with poster-name title and a "
            f"valid extraction-derived title"
            + (" — dry-run" if not apply else " — applying")
        )
        if not rows:
            return

        for i, r in enumerate(rows, 1):
            print(
                f"[{i}/{len(rows)}] {r['content_id']}\n"
                f"  old: {r['old_title']!r}\n"
                f"  new: {r['new_title']!r}"
            )
            if apply:
                conn.execute(
                    "UPDATE contents SET title = ? WHERE content_id = ?",
                    (r["new_title"], r["content_id"]),
                )

        if apply:
            conn.commit()

    print(f"\nDone — {len(rows)} row(s)" + (" (dry-run)" if not apply else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="Write changes to DB (default: dry-run)"
    )
    args = parser.parse_args()
    run(apply=args.apply)


if __name__ == "__main__":
    main()
