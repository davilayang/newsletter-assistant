# src/core/briefs.py
# File-based brief substrate — mirror of core.notes.
#
# Briefs live as YAML-frontmatter markdown files under
# data/briefs/<date>_<slug>.md. The voice agent writes them at reception
# time as exit-ramp prompts; the MCP server exposes them via
# kos://piece/brief/<brief_id> and kos://query/briefs.
#
# A SQLite layer (lifecycle state machine, consumption ledger, CLI
# write-back, voice_eval reducer) is deferred until volume justifies it
# — graduation triggers include `list_briefs` linear scan >100ms past
# ~500 briefs, status-mutation races, and CLI write-back demand.

import logging
import os
import re
import tempfile
import unicodedata

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import yaml

from core.config import settings

log = logging.getLogger(__name__)

BRIEFS_DIR: Path = settings.paths.briefs_dir


@dataclass
class BriefRow:
    brief_id: str
    slug: str
    title: str
    status: str
    question: str
    content_ids: list[str]
    opening_moves: list[str] | None
    related_artifacts: list[dict] | None
    drafted_at: datetime
    body: str
    path: Path
    session_id: str | None = None


# ── Slug generation ──────────────────────────────────────────────────────────


_SLUG_ASCII_WORD_RE = re.compile(r"[a-z0-9]+")
_SLUG_UNICODE_WORD_RE = re.compile(r"\w+", re.UNICODE)


def _slugify_question(question: str, *, brief_id: str) -> str:
    """Kebab-case slug from question's first ~6 content words + 8-char brief_id suffix.

    Tries NFKD-normalised ASCII first so accented Latin transliterates cleanly
    (`évaluer` → `evaluer`). Falls back to a Unicode word match for CJK / other
    scripts so the slug stays meaningful instead of collapsing to `brief-<id8>`.
    """
    ascii_text = (
        unicodedata.normalize("NFKD", question)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    words = _SLUG_ASCII_WORD_RE.findall(ascii_text)[:6]
    if not words:
        words = _SLUG_UNICODE_WORD_RE.findall(question)[:6]
    stem = "-".join(words) if words else "brief"
    return f"{stem}-{brief_id[:8]}"


def _uuid7() -> str:
    """RFC 9562 UUID v7 — 48-bit unix_ms + 4-bit version + 12-bit rand_a +
    2-bit RFC 4122 variant + 62-bit rand_b.

    Hand-rolled because stdlib `uuid.uuid7` lands in Python 3.14; the
    project runs 3.13. Swap to `uuid.uuid7()` when 3.14 is the floor.
    """
    now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000) & ((1 << 48) - 1)
    rand_a = uuid4().int & 0xFFF
    rand_b = uuid4().int & ((1 << 62) - 1)
    raw = (now_ms << 80) | (0x7 << 76) | (rand_a << 64) | (0x2 << 62) | rand_b
    return str(UUID(int=raw))


# ── Frontmatter (de)serialisation ────────────────────────────────────────────


_FM_DELIM = "---\n"


def _serialise(row_fields: dict, body: str) -> str:
    head = yaml.safe_dump(row_fields, sort_keys=False, allow_unicode=True)
    return f"{_FM_DELIM}{head}{_FM_DELIM}\n{body}"


def _parse(text: str) -> tuple[dict, str]:
    if not text.startswith(_FM_DELIM):
        raise ValueError("missing YAML frontmatter delimiter")
    body_start = text.find(f"\n{_FM_DELIM}", len(_FM_DELIM))
    if body_start == -1:
        raise ValueError("unterminated YAML frontmatter")
    head_text = text[len(_FM_DELIM) : body_start]
    body = text[body_start + 1 + len(_FM_DELIM) :].lstrip("\n")
    # Raised as ValueError so every reader's per-file guard skips the brief.
    # An empty or falsy header (`false`, `0`, `[]`) reads as {}, a brief with
    # no fields; knowledge-pipeline's searcher reads headers by the same rule.
    # Any other non-mapping is malformed.
    try:
        fm = yaml.safe_load(head_text) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(fm, dict):
        raise ValueError("YAML frontmatter is not a mapping")
    return fm, body


def _build_fm(
    *,
    brief_id: str,
    slug: str,
    title: str,
    status: str,
    question: str,
    content_ids: list[str],
    opening_moves: list[str] | None,
    related_artifacts: list[dict] | None,
    drafted_at: datetime,
    session_id: str | None,
) -> dict:
    """Single source of truth for the brief frontmatter shape.

    Both `save_brief` (new file) and `update_brief` (rewrite) emit
    frontmatter via this helper. Adding a new brief field means changing
    one dict here, not chasing two character-for-character identical
    constructions in two functions.
    """
    return {
        "brief_id": brief_id,
        "slug": slug,
        "title": title,
        "status": status,
        "question": question,
        "content_ids": content_ids,
        "opening_moves": opening_moves,
        "related_artifacts": related_artifacts,
        "drafted_at": drafted_at.isoformat(),
        "session_id": session_id,
    }


def _atomic_write_text(final_path: Path, text: str) -> None:
    """Write `text` to `final_path` atomically via tempfile + os.replace.

    On any failure between mkstemp and replace, the temp file is removed and
    `final_path` is left untouched (`os.replace` is OS-level atomic).
    """
    fd, tmp_name = tempfile.mkstemp(
        prefix=".tmp_", suffix=".tmp", dir=str(final_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_name, final_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _row_from(fm: dict, body: str, path: Path) -> BriefRow:
    drafted = fm["drafted_at"]
    if isinstance(drafted, str):
        drafted = datetime.fromisoformat(drafted)
    # An unquoted `drafted_at: 2026-10-02` loads as a date; it is midnight UTC
    # that day, so list_briefs can sort and filter it with the other rows.
    if isinstance(drafted, date) and not isinstance(drafted, datetime):
        drafted = datetime(drafted.year, drafted.month, drafted.day)
    if not isinstance(drafted, datetime):
        raise ValueError(f"drafted_at is not a date or datetime: {drafted!r}")
    if drafted.tzinfo is None:
        drafted = drafted.replace(tzinfo=timezone.utc)
    return BriefRow(
        brief_id=fm["brief_id"],
        slug=fm["slug"],
        title=fm["title"],
        status=fm["status"],
        question=fm["question"],
        content_ids=list(fm.get("content_ids") or []),
        opening_moves=list(fm["opening_moves"]) if fm.get("opening_moves") else None,
        related_artifacts=list(fm["related_artifacts"])
        if fm.get("related_artifacts")
        else None,
        drafted_at=drafted,
        body=body,
        path=path,
        session_id=fm.get("session_id"),
    )


# ── save_brief ───────────────────────────────────────────────────────────────


def save_brief(
    *,
    title: str,
    question: str,
    body: str,
    content_ids: list[str],
    opening_moves: list[str] | None = None,
    related_artifacts: list[dict] | None = None,
    session_id: str | None = None,
    briefs_dir: Path | None = None,
) -> BriefRow:
    """Write a new brief under <briefs_dir>/<date>_<slug>.md (atomic).

    Returns the populated BriefRow. Mutations after creation go through
    `update_brief()` (same atomic-rewrite pattern). `save_brief` does not
    accept a `status` arg — new briefs always start as 'drafted'.
    """
    target_dir = briefs_dir if briefs_dir is not None else BRIEFS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    brief_id = _uuid7()
    slug = _slugify_question(question, brief_id=brief_id)
    drafted_at = datetime.now(tz=timezone.utc)
    filename = f"{drafted_at.date().isoformat()}_{slug}.md"
    final_path = target_dir / filename

    fm = _build_fm(
        brief_id=brief_id,
        slug=slug,
        title=title,
        status="drafted",
        question=question,
        content_ids=content_ids,
        opening_moves=opening_moves,
        related_artifacts=related_artifacts,
        drafted_at=drafted_at,
        session_id=session_id,
    )
    text = _serialise(fm, body)
    _atomic_write_text(final_path, text)

    return BriefRow(
        brief_id=brief_id,
        slug=slug,
        title=title,
        status="drafted",
        question=question,
        content_ids=content_ids,
        opening_moves=opening_moves,
        related_artifacts=related_artifacts,
        drafted_at=drafted_at,
        body=body,
        path=final_path,
        session_id=session_id,
    )


# ── update_brief ─────────────────────────────────────────────────────────────


# Sentinel distinguishes "field not patched" from "field patched to None"
# (the latter is the only way to clear optional fields like opening_moves).
_UNSET: Any = object()

_VALID_STATUSES: frozenset[str] = frozenset({"drafted", "done", "dropped"})


def update_brief(
    brief_id: str,
    *,
    title: str = _UNSET,
    question: str = _UNSET,
    body: str = _UNSET,
    status: str = _UNSET,
    content_ids: list[str] = _UNSET,
    opening_moves: list[str] | None = _UNSET,
    related_artifacts: list[dict] | None = _UNSET,
    briefs_dir: Path | None = None,
) -> BriefRow | None:
    """Patch fields of an existing brief; atomic rewrite. Returns updated row,
    or None if brief_id not found.

    Path-stability rule: slug and filename remain tied to the original question
    even when question text is later patched — slug staleness is acceptable.
    Sharing a brief by file path stays stable across edits.
    """
    target_dir = briefs_dir if briefs_dir is not None else BRIEFS_DIR
    existing = read_brief(brief_id, briefs_dir=target_dir)
    if existing is None:
        return None

    if title is not _UNSET and not title.strip():
        raise ValueError("title must be non-empty")
    if question is not _UNSET and not question.strip():
        raise ValueError("question must be non-empty")
    if body is not _UNSET and not body.strip():
        raise ValueError("body must be non-empty")
    if status is not _UNSET and status not in _VALID_STATUSES:
        raise ValueError(
            f"status must be one of {sorted(_VALID_STATUSES)}, got {status!r}"
        )

    new_title = existing.title if title is _UNSET else title
    new_question = existing.question if question is _UNSET else question
    new_body = existing.body if body is _UNSET else body
    new_status = existing.status if status is _UNSET else status
    new_content_ids = existing.content_ids if content_ids is _UNSET else content_ids
    new_opening_moves = (
        existing.opening_moves if opening_moves is _UNSET else opening_moves
    )
    new_related_artifacts = (
        existing.related_artifacts if related_artifacts is _UNSET else related_artifacts
    )

    fm = _build_fm(
        brief_id=existing.brief_id,
        slug=existing.slug,
        title=new_title,
        status=new_status,
        question=new_question,
        content_ids=new_content_ids,
        opening_moves=new_opening_moves,
        related_artifacts=new_related_artifacts,
        drafted_at=existing.drafted_at,
        session_id=existing.session_id,
    )
    text = _serialise(fm, new_body)
    _atomic_write_text(existing.path, text)

    return BriefRow(
        brief_id=existing.brief_id,
        slug=existing.slug,
        title=new_title,
        status=new_status,
        question=new_question,
        content_ids=new_content_ids,
        opening_moves=new_opening_moves,
        related_artifacts=new_related_artifacts,
        drafted_at=existing.drafted_at,
        body=new_body,
        path=existing.path,
        session_id=existing.session_id,
    )


# ── read_brief / list_briefs ─────────────────────────────────────────────────


def _iter_briefs(briefs_dir: Path) -> list[BriefRow]:
    if not briefs_dir.exists():
        return []
    out: list[BriefRow] = []
    for path in briefs_dir.glob("*.md"):
        try:
            text = path.read_text(encoding="utf-8")
            fm, body = _parse(text)
            out.append(_row_from(fm, body, path))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("skipping malformed brief %s: %s", path, exc)
    return out


def count_briefs(*, briefs_dir: Path | None = None) -> int:
    """Return the number of parseable briefs in `briefs_dir`.

    Used by kos://report/corpus-stats so the count agrees with kos://query/briefs (which
    drops malformed / stray .md files). Naive `glob('*.md')` overcounts
    PLAN.md / README.md / leftover tempfiles.
    """
    target_dir = briefs_dir if briefs_dir is not None else BRIEFS_DIR
    return len(_iter_briefs(target_dir))


def read_brief(brief_id: str, *, briefs_dir: Path | None = None) -> BriefRow | None:
    """Return a brief by id, or None if not found.

    Linear scan + frontmatter parse. Fine at <500 briefs. Past that, add an
    index file before reaching for a DB.
    """
    target_dir = briefs_dir if briefs_dir is not None else BRIEFS_DIR
    for row in _iter_briefs(target_dir):
        if row.brief_id == brief_id:
            return row
    return None


def list_briefs(
    *,
    status: str | None = None,
    content_id: str | None = None,
    since: str | None = None,
    limit: int = 50,
    briefs_dir: Path | None = None,
) -> list[BriefRow]:
    """List briefs matching filters, newest first.

    `status` accepts comma-separated values. `since` is an ISO date / datetime
    string; rows with drafted_at < since excluded. `content_id` filters by
    membership in the brief's content_ids list.
    """
    target_dir = briefs_dir if briefs_dir is not None else BRIEFS_DIR
    rows = _iter_briefs(target_dir)

    if status is not None:
        wanted = {s.strip() for s in status.split(",") if s.strip()}
        rows = [r for r in rows if r.status in wanted]
    if content_id is not None:
        rows = [r for r in rows if content_id in r.content_ids]
    if since is not None:
        cutoff = datetime.fromisoformat(since)
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=timezone.utc)
        rows = [r for r in rows if r.drafted_at >= cutoff]

    rows.sort(key=lambda r: r.drafted_at, reverse=True)
    return rows[: max(1, limit)]
