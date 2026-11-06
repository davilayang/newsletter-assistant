"""Add a `note_id: <filename stem>` header line to every note file that lacks one.

The line is inserted as text right after the opening `---`; the rest of the
file, header and body, stays byte-identical, because re-serialising the YAML
would reorder or requote fields. Files that already carry `note_id`, files whose
stem is not a per-note name, and files with no header are left alone.
Idempotent.

Usage:
    uv run python scripts/migrate_note_id_header.py           # dry run
    uv run python scripts/migrate_note_id_header.py --apply   # write
"""

import argparse
import re
import sys

from pathlib import Path

from core.config import settings
from core.notes import _FILENAME_RE, _atomic_write_text

_HAS_NOTE_ID_RE = re.compile(r"^note_id:", re.MULTILINE)


def migrate(notes_dir: Path, *, apply: bool = False) -> tuple[int, int, int]:
    """Returns (notes, changed, skipped). Dry run counts what would change."""
    notes = changed = skipped = 0
    for path in sorted(notes_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        head_end = text.find("\n---\n", 3)
        if (
            _FILENAME_RE.match(path.stem) is None
            or not text.startswith("---\n")
            or head_end == -1
        ):
            skipped += 1
            continue
        notes += 1
        if _HAS_NOTE_ID_RE.search(text[: head_end + 1]):
            continue
        changed += 1
        if apply:
            _atomic_write_text(path, f"---\nnote_id: {path.stem}\n{text[4:]}")
    return notes, changed, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--notes-dir",
        type=Path,
        default=settings.paths.notes_dir,
        help="Notes directory (default: settings.paths.notes_dir)",
    )
    parser.add_argument("--apply", action="store_true", help="Write the changes")
    args = parser.parse_args(argv)

    notes, changed, skipped = migrate(args.notes_dir, apply=args.apply)
    verb = "changed" if args.apply else "would change"
    print(f"notes: {notes}  {verb}: {changed}  skipped: {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
