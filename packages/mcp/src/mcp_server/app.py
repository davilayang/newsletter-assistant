"""FastMCP entrypoint — registers all resources, tools, and prompts.

Runs uvicorn with FastMCP's streamable-HTTP ASGI app at ``/mcp`` plus a
``/health`` route for liveness probes.

Auth is **not** handled at the application layer — the deployment listens on
``0.0.0.0`` inside the container (docker compose network only — no host port),
fronted by a Caddy sidecar that path-routes ``/mcp`` and forwards the original
Host header. Caddy is then exposed to the Tailnet via ``tailscale serve``.
Tailnet membership IS the authorization boundary.

Run with::

    MCP_PORT=8082 MCP_ALLOWED_HOSTS=<tailnet-host> \\
        uv run python -m mcp_server.app
"""

import os

from typing import Any, Literal

from core import briefs as _briefs
from core import notes as _notes
from knowledge import session_store, store

# Imports the upstream `mcp` PyPI package (model-context-protocol SDK).
# This works because we renamed our local package to `mcp_server`, so it no
# longer shadows `mcp` on sys.path.
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from . import prompts as _prompts
from . import resources as _resources
from . import tools as _tools
from ._internal.uri import decode_id_segment, qualifier_to_source_key

# Shared annotation shape for the write-back tools (brief status, note
# content patches, future siblings) — all non-idempotent rewrites of a
# closed-world resource we own. Extracted once 3 tools needed it.
_WRITE_TOOL_DEFAULTS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)


def _build_transport_security() -> TransportSecuritySettings | None:
    """Read ``MCP_ALLOWED_HOSTS`` (comma-separated) and build settings.

    FastMCP defaults to allowing only localhost variants, which 421s any
    request whose Host header is the public/Tailnet hostname. Set
    ``MCP_ALLOWED_HOSTS=<host>:*`` (port wildcard supported) to extend.
    Returns None when the env var is unset, so FastMCP's defaults apply.
    """
    hosts_env = os.environ.get("MCP_ALLOWED_HOSTS", "").strip()
    if not hosts_env:
        return None
    extra = [h.strip() for h in hosts_env.split(",") if h.strip()]
    return TransportSecuritySettings(
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *extra],
    )


mcp = FastMCP("newsletter-assistant", transport_security=_build_transport_security())


# ── Resources ───────────────────────────────────────────────────────────────


@mcp.resource("corpus://stats")
def corpus_stats() -> dict[str, Any]:
    """Corpus-wide counts: articles by source, voice sessions, vector index sizes."""
    return _resources.corpus_stats()


@mcp.resource("kos://report/corpus-stats")
def kos_corpus_stats() -> dict[str, Any]:
    """Corpus-wide counts: articles by source, voice sessions, vector index sizes."""
    return _resources.corpus_stats(
        corpus_path=store.DB_PATH,
        notes_dir=_notes.NOTES_DIR,
        briefs_dir=_briefs.BRIEFS_DIR,
        sessions_path=session_store.DB_PATH,
    )


@mcp.resource("article://{source}/{content_id}")
def article(source: str, content_id: str) -> dict[str, Any]:
    """Article metadata + summary."""
    return _resources.article_resource(
        source_key=qualifier_to_source_key(source),
        content_id=content_id,
        content="summary",
    )


@mcp.resource("kos://piece/article/{id}")
def kos_article(id: str) -> dict[str, Any]:
    """Article metadata + summary, by percent-encoded corpus content_id."""
    return _resources.article_resource(
        source_key=None,
        content_id=decode_id_segment(id),
        db_path=store.DB_PATH,
    )


@mcp.resource("kos://query/neighbors/{id}")
def kos_neighbors(id: str) -> dict[str, Any]:
    """Top-10 semantic neighbors for an article."""
    return _resources.vector_neighbors(
        article_id=decode_id_segment(id), db_path=store.DB_PATH
    )


@mcp.resource("vector://neighbors/{article_id}")
def vector_neighbors(article_id: str) -> dict[str, Any]:
    """Top-10 semantic neighbors for an article."""
    return _resources.vector_neighbors(article_id=article_id)


@mcp.resource("kos://piece/session/{id}")
def kos_session(id: str) -> dict[str, Any]:
    """PII-scrubbed voice session transcript."""
    return _resources.session_transcript(
        session_id=decode_id_segment(id), db_path=session_store.DB_PATH
    )


@mcp.resource("session://transcript/{session_id}")
def session_transcript(session_id: str) -> dict[str, Any]:
    """PII-scrubbed voice session transcript."""
    return _resources.session_transcript(session_id=session_id)


@mcp.resource("note://daily/{date}")
def note(date: str) -> dict[str, Any]:
    """Day aggregate of per-note files for the given date."""
    return _resources.note_resource(date=date)


@mcp.resource("kos://piece/note/{id}")
def kos_note(id: str) -> dict[str, Any]:
    """One note, by its filename stem `<date>_<slug>-<shortid>`."""
    return _resources.note_piece(note_id=decode_id_segment(id))


@mcp.resource("kos://query/notes-by-date/{date}")
def kos_notes_by_date(date: str) -> dict[str, Any]:
    """Day aggregate of per-note files for the given date."""
    return _resources.note_resource(
        date=decode_id_segment(date), notes_dir=_notes.NOTES_DIR
    )


@mcp.resource("kos://query/notes")
def kos_notes() -> dict[str, Any]:
    """Note metadata listing, newest first."""
    return _resources.notes_list_resource(notes_dir=_notes.NOTES_DIR)


@mcp.resource("notes://list")
def notes_list() -> dict[str, Any]:
    """Note metadata listing, newest first; fetch bodies via kos://piece/note/<note_id>."""
    return _resources.notes_list_resource()


@mcp.resource("brief://{brief_id}")
def brief(brief_id: str) -> dict[str, Any]:
    """Single brief by brief_id — voice-agent-authored exit-ramp prompt."""
    return _resources.brief_resource(brief_id=brief_id)


@mcp.resource("kos://piece/brief/{id}")
def kos_brief(id: str) -> dict[str, Any]:
    """Single brief by brief_id — voice-agent-authored exit-ramp prompt."""
    return _resources.brief_resource(
        brief_id=decode_id_segment(id), briefs_dir=_briefs.BRIEFS_DIR
    )


@mcp.resource("kos://query/briefs")
def kos_briefs() -> dict[str, Any]:
    """Brief metadata listing, newest first."""
    return _resources.briefs_list_resource(briefs_dir=_briefs.BRIEFS_DIR)


@mcp.resource("briefs://list")
def briefs_list() -> dict[str, Any]:
    """Brief metadata listing, newest first; fetch full body via kos://piece/brief/<id>."""
    return _resources.briefs_list_resource()


@mcp.resource("extract://{schema}/{article_id}")
async def extract(schema: str, article_id: str) -> dict[str, Any]:
    """Sub-agent extraction (cached) — schemas: claims, quotes, data, conclusions."""
    return await _resources.extract_resource(schema=schema, article_id=article_id)


@mcp.resource("kos://piece/wiki/{id}")
def kos_wiki(id: str) -> dict[str, Any]:
    """One entity's full wiki page — summary, body, `## <Section>` split, `has_derived`."""
    return _resources.wiki_resource(entity_id=decode_id_segment(id))


@mcp.resource("kos://view/article/{id}/full")
def kos_article_full(id: str) -> dict[str, Any]:
    """Article metadata + full body (budget-capped, `truncated` when cut)."""
    return _resources.article_resource(
        source_key=None,
        content_id=decode_id_segment(id),
        content="full",
        db_path=store.DB_PATH,
    )


@mcp.resource("kos://view/article/{id}/extract/{schema}")
async def kos_article_extract(id: str, schema: str) -> dict[str, Any]:
    """Sub-agent extraction (cached) — schemas: claims, quotes, data, conclusions."""
    return await _resources.extract_resource(
        schema=decode_id_segment(schema),
        article_id=decode_id_segment(id),
        db_path=store.DB_PATH,
    )


@mcp.resource("wiki://{entity_id}")
def wiki(entity_id: str) -> dict[str, Any]:
    """One entity's full wiki page — summary, body, `## <Section>` split, `has_derived`."""
    return _resources.wiki_resource(entity_id=entity_id)


# ── Tools ───────────────────────────────────────────────────────────────────


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        openWorldHint=False,
    ),
)
def search_knowledge(
    query: str,
    sources: list[str] | None = None,
    k: int = 10,
    since: str | None = None,
) -> dict[str, Any]:
    """Semantic search across articles, notes, sessions, and the entity wiki.

    Returns a list of URIs and snippets. Fetch full content via the
    ``kos://piece/<kind>/<id>`` resources.

    Args:
        query: free-text search.
        sources: subset of ["articles", "notes", "sessions", "wiki"]; default all.
        k: top-k results (max 50).
        since: ISO date — filters articles by stored_at; other lanes are not
            currently filtered (Phase 2).
    """
    return _tools.search_knowledge(query=query, sources=sources, k=k, since=since)


@mcp.tool(annotations=_WRITE_TOOL_DEFAULTS)
def update_brief_status(
    brief_id: str,
    status: Literal["drafted", "done", "dropped"],
) -> dict[str, Any]:
    """Flip a brief's status — write-back loop for the Apply ramp.

    Call this when the user has acted on a brief (shipped code, dropped the
    thread, etc.) and wants its state updated. Read the brief first via
    ``kos://piece/brief/{brief_id}`` if you need context.

    Args:
        brief_id: UUIDv7 of the brief (from ``kos://piece/brief/`` URI or
            ``kos://query/briefs``).
        status: target state — ``"drafted"``, ``"done"``, or ``"dropped"``.

    Returns the updated brief's metadata: ``{brief_id, slug, title, status,
    drafted_at, path}``. Errors surface as ``isError: true`` tool results
    with text ``"brief not found: <id>"`` for an unknown id (last-writer-
    wins on concurrent calls; no locking).

    Note: ``idempotentHint=False`` — every call rewrites the brief file
    (mtime + I/O side effects) even when the requested status equals the
    current status.
    """
    return _tools.update_brief_status(brief_id=brief_id, status=status)


@mcp.tool(annotations=_WRITE_TOOL_DEFAULTS)
def update_note_content(note_id: str, old_str: str, new_str: str) -> dict[str, Any]:
    """Surgically replace a span inside one voice note (Edit-tool semantics).

    Use this when a voice-captured note has a garbled or weak phrasing you
    want to fix in a stronger session. Read the note first — either the note
    via ``kos://piece/note/{note_id}`` or the metadata via
    ``kos://query/notes`` — to find the ``note_id`` and identify the exact span.

    ``old_str`` MUST match exactly once in the file — include enough
    surrounding context to disambiguate. Pass ``new_str=""`` to delete the
    matched span outright.

    Args:
        note_id: filename stem of the note (``<date>_<slug>-<shortid>``),
            e.g. from ``kos://query/notes``.
        old_str: exact substring currently in the note.
        new_str: replacement substring (empty deletes the span).

    Returns ``{"note_id", "path", "match_count": 1, "bytes_delta"}`` on
    success. Errors surface as ``isError: true`` tool results with text
    ``"no note for id: <id>"`` for an unknown id,
    ``"note_id must match <date>_<slug>-<shortid>, got '<value>'"`` for a
    malformed id, or ``"no match for old_str in <file>"`` /
    ``"ambiguous: old_str matches N times in <file>"`` when the span isn't
    unique (widen the span and retry).
    """
    return _tools.update_note_content(
        note_id=note_id,
        old_str=old_str,
        new_str=new_str,
    )


# ── Prompts ─────────────────────────────────────────────────────────────────


@mcp.prompt()
def deep_dive(article_id: str) -> list[dict[str, str]]:
    """Produce a structured deep-dive markdown note for an article in the corpus."""
    return _prompts.deep_dive(article_id=article_id)


@mcp.prompt()
def extract_session_todos(session_id: str | None = None) -> list[dict[str, str]]:
    """Extract action items from a voice-session transcript and format them as a TODO.md block.

    Defaults to the most recent session if `session_id` is omitted.
    """
    return _prompts.extract_session_todos(session_id=session_id)


def _add_health_route(app):
    """Mount an unauthenticated GET /health route on the FastMCP ASGI app."""
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def health(_request):
        return JSONResponse({"status": "ok"})

    # Insert at the front so it doesn't get shadowed by FastMCP's catch-all routes.
    app.routes.insert(0, Route("/health", health, methods=["GET"]))
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        _add_health_route(mcp.streamable_http_app()),
        host=os.environ.get("MCP_HOST", "127.0.0.1"),
        port=int(os.environ.get("MCP_PORT", "8082")),
        log_level="info",
    )
