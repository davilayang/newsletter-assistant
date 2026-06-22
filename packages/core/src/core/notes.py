# src/core/notes.py
# Local markdown note storage — newest notes at top

import logging
import os
import tempfile

from datetime import date
from pathlib import Path

from core.config import settings

log = logging.getLogger(__name__)

NOTES_DIR: Path = settings.paths.notes_dir


def _atomic_write_text(filepath: Path, text: str) -> None:
    """Write text atomically — tempfile in same dir + os.replace.

    Power loss / SIGKILL mid-write leaves either the old file or the new file
    intact, never a truncated mix. Matches the pattern in
    ``core.briefs._atomic_write_text``.
    """
    filepath.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        dir=filepath.parent, prefix=f".{filepath.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_path, filepath)
    except Exception:
        Path(tmp_path).unlink(missing_ok=True)
        raise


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
    Raises ValueError when ``note_date`` isn't ISO YYYY-MM-DD, when ``old_str``
    is empty or missing, or when ``old_str`` matches more than once.

    Pass ``new_str=""`` to delete the matched span outright.

    Intended for post-hoc cleanup of voice-captured notes from a more
    powerful agentic-CLI session (Reception-with-screen): the stronger LLM
    reads ``note://daily/<date>``, identifies a garbled span, and patches it
    surgically without rewriting the whole day.
    """
    if not old_str:
        raise ValueError("old_str must be non-empty")
    try:
        date.fromisoformat(note_date)
    except ValueError as exc:
        raise ValueError(
            f"note_date must be ISO YYYY-MM-DD, got {note_date!r}"
        ) from exc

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

    _atomic_write_text(filepath, text.replace(old_str, new_str, 1))
    return filepath
