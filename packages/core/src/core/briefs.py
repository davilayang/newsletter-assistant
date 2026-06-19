# src/core/briefs.py
# File-based brief substrate — mirror of core.notes.
#
# Briefs live as YAML-frontmatter markdown files under
# data/briefs/<date>_<slug>.md. The voice agent writes them at reception
# time as exit-ramp prompts; the MCP server exposes them via
# brief://<brief_id> and briefs://list.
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
from datetime import datetime, timezone
from pathlib import Path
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
    target_path: str | None
    opening_moves: list[str] | None
    related_artifacts: list[dict] | None
    drafted_at: datetime
    body: str
    path: Path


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
    fm = yaml.safe_load(head_text) or {}
    return fm, body


def _row_from(fm: dict, body: str, path: Path) -> BriefRow:
    drafted = fm["drafted_at"]
    if isinstance(drafted, str):
        drafted = datetime.fromisoformat(drafted)
    if isinstance(drafted, datetime) and drafted.tzinfo is None:
        drafted = drafted.replace(tzinfo=timezone.utc)
    return BriefRow(
        brief_id=fm["brief_id"],
        slug=fm["slug"],
        title=fm["title"],
        status=fm["status"],
        question=fm["question"],
        content_ids=list(fm.get("content_ids") or []),
        target_path=fm.get("target_path"),
        opening_moves=list(fm["opening_moves"]) if fm.get("opening_moves") else None,
        related_artifacts=list(fm["related_artifacts"])
        if fm.get("related_artifacts")
        else None,
        drafted_at=drafted,
        body=body,
        path=path,
    )


# ── save_brief ───────────────────────────────────────────────────────────────


def save_brief(
    *,
    title: str,
    question: str,
    body: str,
    content_ids: list[str],
    target_path: str | None = None,
    opening_moves: list[str] | None = None,
    related_artifacts: list[dict] | None = None,
    briefs_dir: Path | None = None,
) -> BriefRow:
    """Write a new brief under <briefs_dir>/<date>_<slug>.md (atomic).

    Returns the populated BriefRow. Body + frontmatter frozen post-write —
    there is no `update_brief_body` path. Status mutations rewrite the
    whole file (caller's responsibility; v1 doesn't enforce transitions).
    """
    target_dir = briefs_dir if briefs_dir is not None else BRIEFS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    brief_id = _uuid7()
    slug = _slugify_question(question, brief_id=brief_id)
    drafted_at = datetime.now(tz=timezone.utc)
    filename = f"{drafted_at.date().isoformat()}_{slug}.md"
    final_path = target_dir / filename

    fm = {
        "brief_id": brief_id,
        "slug": slug,
        "title": title,
        "status": "published",
        "question": question,
        "content_ids": content_ids,
        "target_path": target_path,
        "opening_moves": opening_moves,
        "related_artifacts": related_artifacts,
        "drafted_at": drafted_at.isoformat(),
    }
    text = _serialise(fm, body)

    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".tmp", dir=str(target_dir))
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

    return BriefRow(
        brief_id=brief_id,
        slug=slug,
        title=title,
        status="published",
        question=question,
        content_ids=content_ids,
        target_path=target_path,
        opening_moves=opening_moves,
        related_artifacts=related_artifacts,
        drafted_at=drafted_at,
        body=body,
        path=final_path,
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
        except (OSError, ValueError, KeyError) as exc:
            log.warning("skipping malformed brief %s: %s", path, exc)
    return out


def count_briefs(*, briefs_dir: Path | None = None) -> int:
    """Return the number of parseable briefs in `briefs_dir`.

    Used by corpus://stats so the count agrees with briefs://list (which
    drops malformed / stray .md files). Naive `glob('*.md')` overcounts
    PLAN.md / README.md / leftover tempfiles.
    """
    target_dir = briefs_dir if briefs_dir is not None else BRIEFS_DIR
    return len(_iter_briefs(target_dir))


def read_brief(brief_id: str, *, briefs_dir: Path | None = None) -> BriefRow | None:
    """Return a brief by id, or None if not found.

    Linear scan + frontmatter parse. Fine at <500 briefs (plan §6 trigger
    point). Past that, add an index file before reaching for a DB.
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
