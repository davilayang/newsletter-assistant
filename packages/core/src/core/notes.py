# src/core/notes.py
# Local markdown note storage — newest notes at top

import logging

from datetime import date
from pathlib import Path

from core.config import settings

log = logging.getLogger(__name__)

NOTES_DIR: Path = settings.paths.notes_dir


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
        # TODO: atomic write — tempfile in same dir + os.replace. Current
        # read-then-write loses content on interrupt and races concurrent
        # writers (two sessions saving simultaneously).
        existing = filepath.read_text(encoding="utf-8") if filepath.exists() else ""
        filepath.write_text(new_entry + existing, encoding="utf-8")
    except OSError:
        log.exception("Failed to write note to %s", filepath)
        raise

    return filepath
