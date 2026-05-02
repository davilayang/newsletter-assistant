# src/core/notes.py
# Local markdown note storage — newest notes at top

import logging

from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)

# Anchor NOTES_DIR to the project root (packages/core/src/core/notes.py -> root).
_PROJECT_ROOT = Path(__file__).resolve().parents[4]
NOTES_DIR = _PROJECT_ROOT / "data" / "notes"


def save_note(
    content: str,
    article_title: str,
    article_url: str,
    source: str = "Medium",
    personal_connection: str | None = None,
) -> Path:
    """Prepend a note to today's markdown file under data/notes/.

    New notes appear at the top so the most recent is always first.
    Returns the path of the file written to.

    Args:
        content: Note body text.
        article_title: Title of the article.
        article_url: Full URL of the article.
        source: Newsletter source name (default "Medium").
        personal_connection: Optional one-sentence connection to the user's
            active project. When non-empty, written as a bolded line between
            the note body and the entry separator.
    """
    try:
        NOTES_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        log.exception("Failed to create notes directory %s", NOTES_DIR)
        raise

    filepath = NOTES_DIR / f"{date.today()}_notes.md"

    connection_line = (
        f"**Personal connection:** {personal_connection}\n"
        if personal_connection
        else ""
    )
    new_entry = (
        f"## {article_title}\n"
        f"> **Source:** {source} | {article_url}\n\n"
        f"{content}\n"
        f"{connection_line}"
        f"\n---\n\n"
    )

    try:
        existing = filepath.read_text() if filepath.exists() else ""
        filepath.write_text(new_entry + existing)
    except OSError:
        log.exception("Failed to write note to %s", filepath)
        raise

    return filepath
