# src/core/notes.py
# Append-only local markdown note storage

import logging

from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)

# Anchor NOTES_DIR to the project root (packages/core/src/core/notes.py -> root).
_PROJECT_ROOT = Path(__file__).resolve().parents[4]
NOTES_DIR = _PROJECT_ROOT / "data" / "notes"


def save_note(
    content: str, article_title: str, article_url: str, source: str = "Medium"
) -> Path:
    """Append a note to today's markdown file under data/notes/.

    Returns the path of the file written to.
    """
    try:
        NOTES_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        log.exception("Failed to create notes directory %s", NOTES_DIR)
        raise

    filepath = NOTES_DIR / f"{date.today()}_notes.md"

    try:
        with filepath.open("a") as f:
            f.write(
                f"## {article_title}\n"
                f"> **Source:** {source} | {article_url}\n\n"
                f"{content}\n\n---\n\n"
            )
    except OSError:
        log.exception("Failed to write note to %s", filepath)
        raise

    return filepath
