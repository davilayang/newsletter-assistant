"""Pure handler functions for MCP resource URIs.

Each handler takes explicit DB/index paths so it's unit-testable
against fixtures. The FastMCP wrappers in app.py inject the
production paths.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core import briefs as _briefs
from core import notes as _notes
from core.config import settings
from knowledge import session_store, store, vector_store, wiki_pages

from ._internal import redaction
from ._internal.extraction_cache import get_or_compute_extraction
from ._internal.uri import piece_uri

_KNOWN_SOURCES = ("medium", "the_batch", "boring_cashcow")
_TRANSCRIPT_BUDGET = 50_000  # bytes
_FULL_CONTENT_BUDGET = 200_000


def corpus_stats(
    *,
    corpus_path: Path = store.DB_PATH,
    notes_dir: Path = settings.paths.notes_dir,
    briefs_dir: Path = settings.paths.briefs_dir,
    sessions_path: Path = session_store.DB_PATH,
) -> dict[str, Any]:
    """Corpus-wide counts: articles by source, voice sessions, vector index sizes, notes files, briefs."""
    articles: dict[str, int] = {}
    for src in _KNOWN_SOURCES:
        articles[src] = store.count_contents(source_key=src, db_path=corpus_path)

    contents_count = vector_store._get_collection(  # noqa: SLF001
        vector_store.COLLECTION_NAME
    ).count()
    conv_count = vector_store._get_collection(  # noqa: SLF001
        vector_store.CONVERSATIONS_COLLECTION
    ).count()
    notes_count = vector_store._get_collection(  # noqa: SLF001
        vector_store.NOTES_COLLECTION
    ).count()

    notes_files = len(_notes.list_notes(notes_dir=notes_dir))

    briefs_count = (
        _briefs.count_briefs(briefs_dir=briefs_dir) if briefs_dir.exists() else 0
    )

    return {
        "articles": articles,
        "voice_sessions": _voice_session_stats(db_path=sessions_path),
        "notes_files": notes_files,
        "briefs": briefs_count,
        "vector_index": {
            "contents": contents_count,
            "conversations": conv_count,
            "notes": notes_count,
        },
        "as_of": datetime.now(timezone.utc).isoformat(),
    }


def _voice_session_stats(*, db_path: Path = session_store.DB_PATH) -> dict[str, int]:
    recent = session_store.get_recent_sessions(limit=1000, db_path=db_path)
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    last_30 = sum(1 for s in recent if s.started_at >= cutoff)
    return {"total": len(recent), "last_30d": last_30}


def article_resource(
    *,
    source_key: str | None,
    content_id: str,
    content: str = "summary",
    db_path: Path = store.DB_PATH,
) -> dict[str, Any]:
    """Article metadata + (optional) full body. Pass ``content="full"`` for the body."""
    row = store.get_content_by_id(content_id, db_path=db_path)
    if row is None or (source_key is not None and row.source_key != source_key):
        raise LookupError(f"article not found: source={source_key}, id={content_id}")

    body = row.content_md or ""
    out: dict[str, Any] = {
        "id": row.content_id,
        "source": row.source_key,
        "title": row.title,
        "url": row.url,
        "author": row.author,
        "fetched_at": row.stored_at.isoformat() if row.stored_at else None,
        "char_count": len(body),
        "summary": body[:2500],
    }

    if content == "full":
        truncated = False
        if len(body) > _FULL_CONTENT_BUDGET:
            body = body[:_FULL_CONTENT_BUDGET]
            truncated = True
        out["content"] = body
        if truncated:
            out["truncated"] = True

    return out


def vector_neighbors(
    *,
    article_id: str,
    k: int = 10,
    db_path: Path = store.DB_PATH,
) -> dict[str, Any]:
    """Top-k semantic neighbors for an article, returned as article piece URIs with similarity scores."""
    row = store.get_content_by_id(article_id, db_path=db_path)
    if row is None:
        raise LookupError(f"article not found: id={article_id}")

    query_text = row.content_md[:2500] if row.content_md else (row.title or "")
    if not query_text:
        return {"article_id": article_id, "neighbors": []}

    raw = vector_store.search(query=query_text, n_results=k + 1)

    neighbors: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for hit in raw:
        if not hit.content_id or hit.content_id == row.content_id:
            continue
        if hit.content_id in seen_ids:
            continue
        seen_ids.add(hit.content_id)
        sibling = store.get_content_by_id(hit.content_id, db_path=db_path)
        if sibling is None:
            continue
        neighbors.append(
            {
                "uri": piece_uri("article", sibling.content_id),
                "title": hit.title or sibling.title,
                "score": 1.0 - hit.distance,
                "snippet": (hit.chunk or "")[:200],
            }
        )
        if len(neighbors) >= k:
            break

    return {"article_id": article_id, "neighbors": neighbors}


def session_transcript(
    *,
    session_id: str,
    db_path: Path = session_store.DB_PATH,
) -> dict[str, Any]:
    """PII-scrubbed voice-session transcript with summary, turns, and a redaction count."""
    sess = session_store.get_session(session_id, db_path=db_path)
    if sess is None:
        raise LookupError(f"session not found: {session_id}")

    raw_turns = session_store.get_session_turns(session_id, db_path=db_path)

    total_pii = 0
    cleaned_turns: list[dict[str, Any]] = []
    running_bytes = 0
    truncated = False

    for t in raw_turns:
        cleaned_text, count = redaction.redact(t.content)
        encoded = cleaned_text.encode("utf-8")
        if running_bytes + len(encoded) > _TRANSCRIPT_BUDGET:
            truncated = True
            break
        running_bytes += len(encoded)
        cleaned_turns.append(
            {
                "role": t.role,
                "text": cleaned_text,
                "timestamp": t.timestamp.isoformat(),
            }
        )
        # Only count PII in turns we actually return — counting before
        # the budget check would overcount when the loop breaks below.
        total_pii += count

    duration = None
    if sess.ended_at and sess.started_at:
        duration = int((sess.ended_at - sess.started_at).total_seconds())

    summary_text, summary_pii = redaction.redact(sess.summary or "")
    total_pii += summary_pii

    return {
        "session_id": sess.session_id,
        "started_at": sess.started_at.isoformat(),
        "duration_seconds": duration,
        "summary": summary_text,
        "turns": cleaned_turns,
        "pii_redactions": total_pii,
        "truncated": truncated,
    }


def brief_resource(
    *,
    brief_id: str,
    briefs_dir: Path = settings.paths.briefs_dir,
) -> dict[str, Any]:
    """Single brief by brief_id — resolves ``kos://piece/brief/{brief_id}``."""
    row = _briefs.read_brief(brief_id, briefs_dir=briefs_dir)
    if row is None:
        raise LookupError(f"brief not found: {brief_id}")
    content = row.body + _source_prose(row.related_artifacts)
    return {
        "brief_id": row.brief_id,
        "slug": row.slug,
        "title": row.title,
        "status": row.status,
        "question": row.question,
        "content_ids": row.content_ids,
        "opening_moves": row.opening_moves,
        "related_artifacts": row.related_artifacts,
        "drafted_at": row.drafted_at.isoformat(),
        "path": str(row.path),
        "char_count": len(content),
        "content": content,
    }


def _source_prose(artifacts: list[dict] | None) -> str:
    """Read-time provenance block for a brief, built from related_artifacts.

    Synthesised when serving the brief (not stored in the body) so it can't
    drift from related_artifacts via update_brief or human edits. Gives the
    downstream agentic-CLI consumer readable prose to ground / search on when
    the structured content_id is stale or mangled.
    """
    if not artifacts:
        return ""

    def _line(a: dict) -> str:
        title = a.get("title") or a.get("content_id", "")
        url, source = a.get("url"), a.get("source")
        head = f"[{title}]({url})" if url else title
        return f"{head} — {source}" if source else head

    if len(artifacts) == 1:
        return f"\n\n**Source:** {_line(artifacts[0])}"
    bullets = "\n".join(f"- {_line(a)}" for a in artifacts)
    return f"\n\n**Sources:**\n{bullets}"


def briefs_list_resource(
    *,
    status: str | None = None,
    briefs_dir: Path = settings.paths.briefs_dir,
) -> dict[str, Any]:
    """Brief metadata listing — resolves ``kos://query/briefs``.

    Returns metadata only (no body) so the caller can pick which to fetch
    in full via ``kos://piece/brief/<brief_id>``. Optional ``status`` filter accepts
    a comma-separated list (e.g. ``drafted,done``).
    """
    rows = _briefs.list_briefs(status=status, briefs_dir=briefs_dir)
    return {
        "count": len(rows),
        "briefs": [
            {
                "brief_id": r.brief_id,
                "slug": r.slug,
                "title": r.title,
                "status": r.status,
                "question": r.question,
                "content_ids": r.content_ids,
                "drafted_at": r.drafted_at.isoformat(),
            }
            for r in rows
        ],
    }


def note_resource(
    *,
    date: str,
    notes_dir: Path = settings.paths.notes_dir,
) -> dict[str, Any]:
    """Day aggregate of per-note files — resolves ``kos://query/notes-by-date/{date}``.

    Concatenates every note whose ``date`` matches (newest within-day first),
    each entry prefixed by ``## <title>`` and a ``> **Source:**`` line. Lets
    an agentic-CLI caller grep a whole day's notes without walking
    ``kos://query/notes`` first.
    """
    day_notes = [
        n for n in _notes.list_notes(notes_dir=notes_dir) if n.date.isoformat() == date
    ]
    if not day_notes:
        raise LookupError(f"note not found: {date}")
    blocks: list[str] = []
    for n in day_notes:
        src = f"{n.source} | {n.url}" if n.url else n.source
        blocks.append(f"## {n.title}\n> **Source:** {src}\n\n{n.body}".rstrip() + "\n")
    content = "\n---\n\n".join(blocks)
    return {
        "date": date,
        "note_count": len(day_notes),
        "note_ids": [n.note_id for n in day_notes],
        "char_count": len(content),
        "content": content,
    }


def note_piece(*, note_id: str, notes_dir: Path | None = None) -> dict[str, Any]:
    """One note by its filename stem — resolves ``kos://piece/note/{stem}``."""
    n = _notes.read_note(note_id, notes_dir=notes_dir)
    if n is None:
        raise LookupError(f"note not found: {note_id}")
    src = f"{n.source} | {n.url}" if n.url else n.source
    content = f"## {n.title}\n> **Source:** {src}\n\n{n.body}".rstrip() + "\n"
    return {
        "note_id": n.note_id,
        "date": n.date.isoformat(),
        "title": n.title,
        "session_id": n.session_id,
        "char_count": len(content),
        "content": content,
    }


def notes_list_resource(
    *,
    notes_dir: Path = settings.paths.notes_dir,
) -> dict[str, Any]:
    """Note metadata listing — resolves ``kos://query/notes``.

    Returns metadata only (no body) so the caller can pick which to fetch
    via ``kos://piece/note/{note_id}`` or patch by ``note_id`` via
    the ``update_note_content`` tool.
    """
    rows = _notes.list_notes(notes_dir=notes_dir)
    return {
        "count": len(rows),
        "notes": [
            {
                "note_id": r.note_id,
                "date": r.date.isoformat(),
                "title": r.title,
                "source": r.source,
                "url": r.url,
                "session_id": r.session_id,
                "entities": list(r.entities),
                "promote": r.promote,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ],
    }


def wiki_resource(*, entity_id: str) -> dict[str, Any]:
    """Full kp wiki page for one entity — resolves ``kos://piece/wiki/{entity_id}``.

    Returns the parsed WikiPage payload (summary, has_derived, body, section
    split, related titles, source refs). Used by the agentic-CLI hand-off to
    read a user-produced-claim page. Raises LookupError when the page is
    pruned/absent (kp's `_wiki_dir` unset, entity id not in resolve.json, or
    the rendered .md is missing).
    """
    page = wiki_pages.fetch_entity(entity_id)
    if page is None:
        raise LookupError(f"wiki entity not found: {entity_id}")
    return {
        "entity_id": page.entity_id,
        "title": page.title,
        "entity_type": page.entity_type,
        "summary": page.summary,
        "num_sources": page.num_sources,
        "related": list(page.related),
        "sources": list(page.sources),
        "has_derived": page.has_derived,
        "body": page.body,
        "sections": dict(page.sections),
    }


async def extract_resource(
    *,
    schema: str,
    article_id: str,
    db_path: Path = store.DB_PATH,
) -> dict[str, Any]:
    """Cached sub-agent extraction for one of: claims, quotes, data, conclusions."""
    row = store.get_content_by_id(article_id, db_path=db_path)
    if row is None:
        raise LookupError(f"article not found: id={article_id}")
    return await get_or_compute_extraction(
        content_id=article_id,
        schema=schema,
        content_md=row.content_md or "",
        db_path=db_path,
    )
