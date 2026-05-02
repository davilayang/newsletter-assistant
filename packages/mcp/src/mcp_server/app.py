"""FastMCP entrypoint — registers all resources, tools, and prompts.

Run modes (selected by ``MCP_TRANSPORT`` env var):
- ``stdio`` (default): for local Claude Code subprocess use. Run with::

      uv run python -m mcp_server.app

- ``streamable-http``: for cloud deployment behind Tailscale Serve. Run with::

      MCP_TRANSPORT=streamable-http MCP_PORT=8082 uv run python -m mcp_server.app

  Host defaults to ``127.0.0.1`` (Tailscale Serve handles external exposure).
  Mounts ``/health`` for readiness checks and ``/mcp`` for the MCP endpoint.
"""

import os

from typing import Any

# Imports the upstream `mcp` PyPI package (model-context-protocol SDK).
# This works because we renamed our local package to `mcp_server`, so it no
# longer shadows `mcp` on sys.path.
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from . import prompts as _prompts
from . import resources as _resources
from . import tools as _tools
from .uri import qualifier_to_source_key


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


@mcp.resource("article://{source}/{content_id}")
def article(source: str, content_id: str) -> dict[str, Any]:
    """Article metadata + summary."""
    return _resources.article_resource(
        source_key=qualifier_to_source_key(source),
        content_id=content_id,
        content="summary",
    )


@mcp.resource("vector://neighbors/{article_id}")
def vector_neighbors(article_id: str) -> dict[str, Any]:
    """Top-10 semantic neighbors for an article."""
    return _resources.vector_neighbors(article_id=article_id)


@mcp.resource("session://transcript/{session_id}")
def session_transcript(session_id: str) -> dict[str, Any]:
    """PII-scrubbed voice session transcript."""
    return _resources.session_transcript(session_id=session_id)


@mcp.resource("note://daily/{date}")
def note(date: str) -> dict[str, Any]:
    """Daily voice-session notes file (markdown)."""
    return _resources.note_resource(date=date)


@mcp.resource("extract://{schema}/{article_id}")
async def extract(schema: str, article_id: str) -> dict[str, Any]:
    """Sub-agent extraction (cached) — schemas: claims, quotes, data, conclusions."""
    return await _resources.extract_resource(schema=schema, article_id=article_id)


# ── Tools ───────────────────────────────────────────────────────────────────


@mcp.tool()
def search_knowledge(
    query: str,
    sources: list[str] | None = None,
    k: int = 10,
    since: str | None = None,
) -> dict[str, Any]:
    """Semantic search across articles and notes.

    Returns a list of URIs and snippets. Fetch full content via the
    article:// or note:// resources. Voice sessions are deferred to Phase 2.

    Args:
        query: free-text search.
        sources: subset of ["articles", "notes"]; default all.
        k: top-k results (max 50).
        since: ISO date — filters articles by stored_at; notes are not
            currently filtered (Phase 2).
    """
    return _tools.search_knowledge(query=query, sources=sources, k=k, since=since)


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
    import logging
    import os

    transport = os.environ.get("MCP_TRANSPORT", "stdio")

    if transport == "stdio":
        mcp.run()
    elif transport in ("streamable-http", "sse"):
        import uvicorn

        from mcp_server.auth import ENV_VAR as _BEARER_ENV
        from mcp_server.auth import maybe_apply

        host = os.environ.get("MCP_HOST", "127.0.0.1")
        port = int(os.environ.get("MCP_PORT", "8082"))
        if transport == "streamable-http":
            app = _add_health_route(mcp.streamable_http_app())
        else:
            app = _add_health_route(mcp.sse_app())
        app = maybe_apply(app)
        if not os.environ.get(_BEARER_ENV, "").strip():
            logging.getLogger(__name__).warning(
                "%s not set — HTTP transport running without auth. "
                "Set this in production.",
                _BEARER_ENV,
            )
        uvicorn.run(app, host=host, port=port, log_level="info")
    else:
        raise ValueError(
            f"unsupported MCP_TRANSPORT={transport!r}; "
            "expected one of: stdio, streamable-http, sse"
        )
