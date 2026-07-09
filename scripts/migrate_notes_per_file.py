"""Throwaway migration: `data/notes/<date>_notes.md` day-files → per-note files.

Idempotent — filename shortid is content-hashed in (title, session_id, date, body),
so re-running against the same day-file produces the same output filenames.

Usage:
    uv run python scripts/migrate_notes_per_file.py                       # dry run
    uv run python scripts/migrate_notes_per_file.py --apply               # write per-note files (day-files RETAINED)
    uv run python scripts/migrate_notes_per_file.py --apply --delete-day-files  # write + delete day-files

Default `--apply` retains source day-files. Verify the per-note files first,
then explicitly opt-in to deletion — silent parser skips can lose entries the
regex doesn't recognize, so the source stays until you say otherwise.
"""

import argparse
import re
import sys

from datetime import date, datetime, timezone
from pathlib import Path

from core.config import settings
from core.notes import save_note

_DAY_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_notes\.md$")
_ENTRY_RE = re.compile(
    r"^## (?P<title>.+)\n> \*\*Source:\*\* (?P<meta>.+)$",
    re.MULTILINE,
)


def _day_of(path: Path) -> date | None:
    m = _DAY_FILE_RE.match(path.name)
    return date.fromisoformat(m.group(1)) if m else None


def _parse_entries(text: str) -> list[dict]:
    matches = list(_ENTRY_RE.finditer(text))
    out: list[dict] = []
    for i, m in enumerate(matches):
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[body_start:body_end].strip()
        body = re.sub(r"\n*-{3,}\s*$", "", body).strip()

        parts = [p.strip() for p in m.group("meta").split(" | ")]
        source = parts[0] if parts else ""
        url = parts[1] if len(parts) > 1 else ""
        session_id = next(
            (p[len("session:") :] for p in parts[2:] if p.startswith("session:")),
            None,
        )
        out.append(
            {
                "title": m.group("title"),
                "source": source,
                "url": url,
                "session_id": session_id,
                "body": body,
            }
        )
    return out


def migrate(
    notes_dir: Path,
    *,
    apply: bool = False,
    delete_day_files: bool = False,
) -> tuple[int, int, list[str]]:
    """Migrate every day-file under notes_dir. Returns (day_files, notes_written, warnings)."""
    day_files = sorted(p for p in notes_dir.glob("*.md") if _DAY_FILE_RE.match(p.name))
    warnings: list[str] = []
    notes_written = 0

    for day_file in day_files:
        day = _day_of(day_file)
        if day is None:
            continue
        text = day_file.read_text(encoding="utf-8")
        entries = _parse_entries(text)
        if not entries:
            warnings.append(f"{day_file.name}: no entries parsed — skipping")
            continue

        # Reverse so file-order (newest-first in the day-file) maps to
        # ascending timestamps within the day. Each per-note file's
        # updated_at is stamped from that ordering so list_notes ordering
        # matches what the day-file already showed.
        entries_written = 0
        entries_skipped = 0
        for idx, entry in enumerate(reversed(entries)):
            if not entry["title"].strip():
                warnings.append(
                    f"{day_file.name}: entry #{idx} has empty title — skipping"
                )
                entries_skipped += 1
                continue

            fake_now = datetime(
                day.year, day.month, day.day, 0, 0, idx, tzinfo=timezone.utc
            )
            if apply:
                save_note(
                    entry["body"],
                    entry["title"],
                    entry["url"],
                    source=entry["source"] or "unknown",
                    session_id=entry["session_id"],
                    notes_dir=notes_dir,
                    now=fake_now,
                )
            entries_written += 1

        notes_written += entries_written

        # Delete source day-file only when the caller explicitly opts in AND
        # every parsed entry landed as a per-note file. Malformed entries the
        # regex silently drops don't hit `entries_skipped` — an extra guard
        # against silent loss is that day-files stay by default; the user
        # verifies + rms them themselves once the per-note files look right.
        if apply and delete_day_files and entries_skipped == 0:
            day_file.unlink()
        elif apply and entries_skipped > 0:
            warnings.append(
                f"{day_file.name}: {entries_skipped} entries skipped — day-file retained"
            )

    return len(day_files), notes_written, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--notes-dir",
        type=Path,
        default=settings.paths.notes_dir,
        help="Notes directory (default: settings.paths.notes_dir)",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Actually write files (default: dry-run)"
    )
    parser.add_argument(
        "--delete-day-files",
        action="store_true",
        help="With --apply, delete source day-files after successful write "
        "(default: retain, verify manually, then rm).",
    )
    args = parser.parse_args(argv)

    if not args.notes_dir.exists():
        print(f"notes_dir does not exist: {args.notes_dir}", file=sys.stderr)
        return 1

    day_files, notes_written, warnings = migrate(
        args.notes_dir, apply=args.apply, delete_day_files=args.delete_day_files
    )
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] day-files: {day_files}, notes: {notes_written}")
    for w in warnings:
        print(f"  warn: {w}")
    if not args.apply:
        print("(re-run with --apply to write per-note files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
