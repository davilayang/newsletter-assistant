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


def update_note_content(
    *,
    note_date: str,
    old_str: str,
    new_str: str,
    notes_dir: Path | None = None,
) -> Path | None:
    """Surgical replace inside a daily note (Edit-tool semantics).

    Returns the path written, or None when no note exists for ``note_date``.
    Raises ValueError when ``old_str`` is empty, missing from the file, or
    matches more than once.

    Intended for post-hoc cleanup of voice-captured notes from a more
    powerful agentic-CLI session (Reception-with-screen): the stronger LLM
    reads ``note://daily/<date>``, identifies a garbled span, and patches it
    surgically without rewriting the whole day.
    """
    if not old_str:
        raise ValueError("old_str must be non-empty")

    target_dir = notes_dir if notes_dir is not None else NOTES_DIR
    filepath = target_dir / f"{note_date}_notes.md"
    if not filepath.exists():
        return None

    text = filepath.read_text(encoding="utf-8")
    count = text.count(old_str)
    if count == 0:
        raise ValueError(f"no match for old_str in {filepath.name}")
    if count > 1:
        raise ValueError(
            f"ambiguous: old_str matches {count} times in {filepath.name}; "
            "include more surrounding context to make it unique"
        )

    filepath.write_text(text.replace(old_str, new_str, 1), encoding="utf-8")
    return filepath
