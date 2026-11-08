# src/core/notes.py
# Per-note markdown storage. One file per note under data/notes/,
# named <date>_<slug>-<shortid>.md, with YAML frontmatter + body.
#
# The <shortid> is content-hashed (title | session_id | date) so the
# migration script and repeated agent saves are idempotent on identical
# input, and distinct titles/sessions never collide on the same day.

import hashlib
import logging
import os
import re
import tempfile
import unicodedata

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from core.config import settings

log = logging.getLogger(__name__)

NOTES_DIR: Path = settings.paths.notes_dir

_FM_DELIM = "---\n"
_SHORTID_RE = re.compile(r"[a-f0-9]{6}$")
# Slug charset restricted to what _slugify emits — [a-z0-9-]+ — so an
# untrusted `note_id` (from an MCP caller) cannot smuggle path separators
# or `..` through `read_note` / `update_note_content` into filesystem I/O.
_FILENAME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})_([a-z0-9]+(?:-[a-z0-9]+)*)-([a-f0-9]{6})$"
)


@dataclass(frozen=True)
class NoteRow:
    """One parsed note file. Read-only view."""

    note_id: str  # filename stem: "<date>_<slug>-<shortid>"
    date: date
    title: str
    source: str
    url: str
    body: str
    session_id: str | None = None
    entities: tuple[str, ...] = ()
    promote: bool = False
    updated_at: datetime | None = None


def _slugify(title: str) -> str:
    ascii_text = (
        unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug or "note"


def _shortid(title: str, session_id: str | None, day: date, body: str) -> str:
    """Content-hashed shortid.

    Includes `body` so two notes with the same (title, session_id, date) but
    different content never collide — a real risk when a session has no
    session_id (older data) and the user saves multiple sub-notes under the
    same article title. Filename stays fixed after save: subsequent
    ``update_note_content`` edits do NOT re-mint the shortid (the shortid is
    only computed inside ``save_note``).
    """
    key = f"{title}|{session_id or day.isoformat()}|{body}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:6]


def _build_note_id(day: date, title: str, session_id: str | None, body: str) -> str:
    return (
        f"{day.isoformat()}_{_slugify(title)}-{_shortid(title, session_id, day, body)}"
    )


def _serialise(fm: dict, body: str) -> str:
    head = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True)
    return f"{_FM_DELIM}{head}{_FM_DELIM}\n{body}"


def _parse(text: str) -> tuple[dict, str]:
    if not text.startswith(_FM_DELIM):
        raise ValueError("missing YAML frontmatter delimiter")
    body_start = text.find(f"\n{_FM_DELIM}", len(_FM_DELIM))
    if body_start == -1:
        raise ValueError("unterminated YAML frontmatter")
    head_text = text[len(_FM_DELIM) : body_start]
    body = text[body_start + 1 + len(_FM_DELIM) :].lstrip("\n")
    # Raised as ValueError so every reader's per-file guard skips the note.
    # An empty or falsy header (`false`, `0`, `[]`) reads as {}, a note with
    # no fields; knowledge-pipeline's searcher reads headers by the same rule.
    # Any other non-mapping is malformed.
    try:
        fm = yaml.safe_load(head_text) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(fm, dict):
        raise ValueError("YAML frontmatter is not a mapping")
    return fm, body


def _row_from(fm: dict, body: str, path: Path) -> NoteRow:
    note_id = path.stem
    m = _FILENAME_RE.match(note_id)
    if m is None:
        raise ValueError(f"filename does not match per-note pattern: {path.name}")
    # The header `note_id` is what other repos read as the id; the stem is
    # what NA opens by. A disagreement is malformed, not resolved either way.
    if "note_id" in fm and fm["note_id"] != note_id:
        raise ValueError(f"header note_id {fm['note_id']!r} != filename stem")
    day = date.fromisoformat(m.group(1))
    updated_raw = fm.get("updated_at")
    updated_at: datetime | None = None
    if isinstance(updated_raw, datetime):
        updated_at = (
            updated_raw
            if updated_raw.tzinfo
            else updated_raw.replace(tzinfo=timezone.utc)
        )
    elif isinstance(updated_raw, str):
        try:
            parsed = datetime.fromisoformat(updated_raw)
            updated_at = (
                parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            )
        except ValueError:
            updated_at = None
    return NoteRow(
        note_id=note_id,
        date=day,
        title=str(fm.get("title", "")),
        source=str(fm.get("source", "")),
        url=str(fm.get("url", "")),
        body=body.rstrip() + "\n" if body.strip() else "",
        session_id=fm.get("session_id"),
        entities=tuple(fm.get("entities") or ()),
        promote=bool(fm.get("promote", False)),
        updated_at=updated_at,
    )


def _atomic_write_text(filepath: Path, text: str) -> None:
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


def _iter_notes(notes_dir: Path) -> list[NoteRow]:
    if not notes_dir.exists():
        return []
    out: list[NoteRow] = []
    for path in notes_dir.glob("*.md"):
        if _FILENAME_RE.match(path.stem) is None:
            continue
        try:
            fm, body = _parse(path.read_text(encoding="utf-8"))
            out.append(_row_from(fm, body, path))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("skipping malformed note %s: %s", path, exc)
    return out


def list_notes(notes_dir: Path | None = None) -> list[NoteRow]:
    """All notes across per-note files, newest-first by creation date.

    Sort key: `(date, note_id)` DESC — matches the UI's date-group header
    (`_date_group_label(note.date)`) so a promote flip does not reshuffle
    the note into a different group. note_id breaks ties deterministically.
    """
    target_dir = notes_dir if notes_dir is not None else NOTES_DIR
    rows = _iter_notes(target_dir)
    rows.sort(key=lambda r: (r.date, r.note_id), reverse=True)
    return rows


def read_note(note_id: str, notes_dir: Path | None = None) -> NoteRow | None:
    """Fetch one note by its `note_id` (= filename stem)."""
    if _FILENAME_RE.match(note_id) is None:
        return None
    target_dir = notes_dir if notes_dir is not None else NOTES_DIR
    path = target_dir / f"{note_id}.md"
    if not path.exists():
        return None
    try:
        fm, body = _parse(path.read_text(encoding="utf-8"))
        return _row_from(fm, body, path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("skipping malformed note %s: %s", path, exc)
        return None


def save_note(
    content: str,
    article_title: str,
    article_url: str,
    source: str = "Medium",
    personal_connection: str | None = None,
    session_id: str | None = None,
    *,
    entities: list[str] | None = None,
    promote: bool = False,
    notes_dir: Path | None = None,
    now: datetime | None = None,
) -> Path:
    """Write one note file under ``notes_dir/<date>_<slug>-<shortid>.md``.

    Filename is deterministic in ``(title, session_id, date)`` — re-saving
    the same triple overwrites the same file (idempotent). Distinct
    sessions or titles get distinct files even on same-day repeats.
    """
    target_dir = notes_dir if notes_dir is not None else NOTES_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    ts = now or datetime.now(tz=timezone.utc)
    day = ts.date()

    body_parts = [content.rstrip()]
    if personal_connection:
        body_parts.append(f"\n**Personal connection:** {personal_connection}")
    body = "\n".join(body_parts) + "\n"

    note_id = _build_note_id(day, article_title, session_id, body)
    final_path = target_dir / f"{note_id}.md"

    fm = {
        "note_id": note_id,
        "title": article_title,
        "date": day.isoformat(),
        "source": source,
        "url": article_url,
        "session_id": session_id,
        "entities": list(dict.fromkeys(entities or ()))[:5],
        "promote": promote,
        "updated_at": ts.isoformat(),
    }
    _atomic_write_text(final_path, _serialise(fm, body))
    return final_path


def update_note_content(
    *,
    note_id: str,
    old_str: str,
    new_str: str,
    notes_dir: Path | None = None,
) -> Path | None:
    """Surgical replace inside one note's body (Edit-tool semantics).

    Returns the path written, or None when no note exists for ``note_id``.
    Raises ValueError when ``note_id`` isn't a valid per-note filename
    stem, ``old_str`` is empty, missing, or matches more than once.
    Pass ``new_str=""`` to delete the matched span.
    """
    if not old_str:
        raise ValueError("old_str must be non-empty")
    if _FILENAME_RE.match(note_id) is None:
        raise ValueError(f"note_id must match <date>_<slug>-<shortid>, got {note_id!r}")

    target_dir = notes_dir if notes_dir is not None else NOTES_DIR
    filepath = target_dir / f"{note_id}.md"
    if not filepath.exists():
        return None

    text = filepath.read_text(encoding="utf-8")

    # Restrict search + replace to the body so `update_note_content`'s
    # Edit-tool semantics can't accidentally rewrite YAML frontmatter
    # fields (e.g. a caller passing `title: foo` as old_str would corrupt
    # the structured metadata). The body starts after the second `---\n`
    # delimiter — see `_parse` for the same split.
    if not text.startswith(_FM_DELIM):
        raise ValueError(f"missing YAML frontmatter delimiter in {filepath.name}")
    body_start = text.find(f"\n{_FM_DELIM}", len(_FM_DELIM))
    if body_start == -1:
        raise ValueError(f"unterminated YAML frontmatter in {filepath.name}")
    head = text[: body_start + 1 + len(_FM_DELIM)]
    body = text[body_start + 1 + len(_FM_DELIM) :]

    count = body.count(old_str)
    if count == 0:
        raise ValueError(f"no match for old_str in {filepath.name}")
    if count > 1:
        raise ValueError(
            f"ambiguous: old_str matches {count} times in {filepath.name}; "
            "include more surrounding context to make it unique"
        )

    _atomic_write_text(filepath, head + body.replace(old_str, new_str, 1))
    return filepath


def set_note_promote(
    note_id: str,
    promote: bool,
    *,
    notes_dir: Path | None = None,
    now: datetime | None = None,
) -> NoteRow | None:
    """Flip `promote` in frontmatter; preserves body + all other fields;
    bumps `updated_at`. Returns updated NoteRow, or None if not found."""
    if _FILENAME_RE.match(note_id) is None:
        raise ValueError(f"note_id must match <date>_<slug>-<shortid>, got {note_id!r}")

    target_dir = notes_dir if notes_dir is not None else NOTES_DIR
    filepath = target_dir / f"{note_id}.md"
    if not filepath.exists():
        return None

    fm, body = _parse(filepath.read_text(encoding="utf-8"))
    fm["promote"] = bool(promote)
    fm["updated_at"] = (now or datetime.now(tz=timezone.utc)).isoformat()
    _atomic_write_text(filepath, _serialise(fm, body))
    return _row_from(fm, body, filepath)


def set_note_entities(
    note_id: str,
    entities: list[str],
    *,
    notes_dir: Path | None = None,
    now: datetime | None = None,
) -> NoteRow | None:
    """Set `entities` in frontmatter (cap 5, order preserved); preserves
    body + all other fields; bumps `updated_at`. Backfill lane for older
    notes. Returns updated NoteRow, or None if not found."""
    if _FILENAME_RE.match(note_id) is None:
        raise ValueError(f"note_id must match <date>_<slug>-<shortid>, got {note_id!r}")

    target_dir = notes_dir if notes_dir is not None else NOTES_DIR
    filepath = target_dir / f"{note_id}.md"
    if not filepath.exists():
        return None

    fm, body = _parse(filepath.read_text(encoding="utf-8"))
    fm["entities"] = list(dict.fromkeys(entities))[:5]
    fm["updated_at"] = (now or datetime.now(tz=timezone.utc)).isoformat()
    _atomic_write_text(filepath, _serialise(fm, body))
    return _row_from(fm, body, filepath)
