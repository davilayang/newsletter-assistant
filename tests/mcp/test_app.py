"""Tests for the FastMCP wrapper layer in mcp_server.app.

The per-handler tests (test_tools.py, test_update_brief_status.py) call
the pure handlers directly. This module exercises the ``@mcp.tool`` /
``@mcp.resource`` registrations themselves so a typo in a
``ToolAnnotations`` field name (silently dropped by pydantic's default
``extra='ignore'``) can't ship undetected.
"""

import json

from datetime import datetime
from urllib.parse import quote

import pytest

from mcp.shared.exceptions import McpError
from mcp_server import app


def _tool(name: str):
    return app.mcp._tool_manager._tools[name]  # noqa: SLF001 — registry access


def test_search_knowledge_registered_as_read_only():
    tool = _tool("search_knowledge")
    ann = tool.annotations
    assert ann is not None
    assert ann.readOnlyHint is True
    assert ann.openWorldHint is False


def test_update_brief_status_registered_with_write_annotations():
    tool = _tool("update_brief_status")
    ann = tool.annotations
    assert ann is not None
    assert ann.readOnlyHint is False
    assert ann.destructiveHint is False
    assert ann.idempotentHint is False
    assert ann.openWorldHint is False


def test_update_brief_status_input_schema_enumerates_status_values():
    """status: Literal['drafted','done','dropped'] must emit a JSON-schema
    enum so the LLM doesn't guess invalid values at generation time."""
    tool = _tool("update_brief_status")
    schema = tool.parameters
    status_prop = schema["properties"]["status"]
    assert status_prop.get("enum") == ["drafted", "done", "dropped"]


def test_update_note_content_registered_with_write_annotations():
    tool = _tool("update_note_content")
    ann = tool.annotations
    assert ann is not None
    assert ann.readOnlyHint is False
    assert ann.destructiveHint is False
    assert ann.idempotentHint is False
    assert ann.openWorldHint is False


def test_write_tools_share_annotations_object():
    """All write tools should pick up the shared _WRITE_TOOL_DEFAULTS so a
    drift between them can't happen silently."""
    brief_ann = _tool("update_brief_status").annotations
    note_ann = _tool("update_note_content").annotations
    assert brief_ann is note_ann is app._WRITE_TOOL_DEFAULTS  # noqa: SLF001


async def _read(uri: str) -> dict:
    """Read one resource through an in-process client, so FastMCP's own
    template matching is exercised (the handler tests above bypass it)."""
    from mcp.shared.memory import create_connected_server_and_client_session

    # Re-raised outside the session: inside it, anyio wraps the error in an
    # ExceptionGroup when the task group closes.
    error: McpError | None = None
    async with create_connected_server_and_client_session(app.mcp) as client:
        try:
            result = await client.read_resource(uri)
        except McpError as exc:
            error = exc
    if error is not None:
        raise error
    return json.loads(result.contents[0].text)


async def test_kos_piece_article_resolves_url_based_id_through_client(
    corpus_path, monkeypatch
):
    """A URL-based content_id, percent-encoded as one segment, reads back."""
    from knowledge import store

    content_id = "web::https://ex.com/a?id=3#top"
    store.upsert_content_result(
        content_id=content_id,
        source_key="web",
        content_md="Body of the post.",
        scrape_status="full",
        fetch_tier="jina",
        fetch_attempts=1,
        title="A post",
        author="",
        url="https://ex.com/a?id=3#top",
        content_date=None,
        content_origin="user",
        db_path=corpus_path,
    )
    monkeypatch.setattr(store, "DB_PATH", corpus_path)

    body = await _read(f"kos://piece/article/{quote(content_id, safe=':')}")

    assert body["id"] == content_id


async def test_kos_piece_note_reads_one_note_by_stem(tmp_path, monkeypatch):
    """Two notes on one day are two pieces; an unknown stem is not found."""
    from core import notes

    monkeypatch.setattr(notes, "NOTES_DIR", tmp_path)
    now = datetime(2026, 11, 3, 9, 0)
    first = notes.save_note("first body", "Alpha", "https://x/a", now=now)
    notes.save_note("second body", "Beta", "https://x/b", now=now)

    body = await _read(f"kos://piece/note/{first.stem}")

    assert body["note_id"] == first.stem
    assert body["title"] == "Alpha"
    assert "first body" in body["content"]
    assert "second body" not in body["content"]
    with pytest.raises(McpError):
        await _read("kos://piece/note/2026-11-03_missing-abcdef")


async def test_kos_piece_session_reads_transcript(
    sessions_path, session_id_seeded, monkeypatch
):
    from knowledge import session_store

    monkeypatch.setattr(session_store, "DB_PATH", sessions_path)

    body = await _read(f"kos://piece/session/{session_id_seeded}")

    assert body["session_id"] == session_id_seeded
    assert body["turns"]


async def test_kos_piece_brief_reads_by_uuid(tmp_path, monkeypatch):
    from core import briefs

    from tests.mcp.conftest import seed_brief

    monkeypatch.setattr(briefs, "BRIEFS_DIR", tmp_path)
    row = seed_brief(tmp_path, title="Try X")

    body = await _read(f"kos://piece/brief/{row.brief_id}")

    assert body["brief_id"] == row.brief_id
    assert body["title"] == "Try X"


async def test_kos_piece_wiki_reads_entity_page(tmp_path, monkeypatch):
    from knowledge import wiki_pages

    from tests.mcp.test_resources import _seed_wiki

    wiki = _seed_wiki(tmp_path)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    body = await _read("kos://piece/wiki/e_ah")

    assert body["entity_id"] == "e_ah"
    assert body["title"] == "Agent harness"


async def test_kos_view_article_extract_reads_schema(corpus_path, monkeypatch):
    from unittest.mock import AsyncMock, patch

    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", corpus_path)
    fake = type(
        "R",
        (),
        {"text": json.dumps({"items": [{"text": "c1"}]}), "input_tokens": 1},
    )()
    fake.output_tokens = 1

    with patch(
        "mcp_server._internal.extraction_cache.llm_call",
        new=AsyncMock(return_value=fake),
    ):
        body = await _read("kos://view/article/medium::aaa/extract/claims")

    assert body["article_id"] == "medium::aaa"
    assert body["schema"] == "claims"


async def test_kos_query_neighbors_of_article(corpus_path, chroma, monkeypatch):
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", corpus_path)

    body = await _read("kos://query/neighbors/medium::aaa")

    assert body["article_id"] == "medium::aaa"
    assert isinstance(body["neighbors"], list)


async def test_kos_query_notes_by_date_aggregates_one_day(tmp_path, monkeypatch):
    from core import notes

    monkeypatch.setattr(notes, "NOTES_DIR", tmp_path)
    notes.save_note("b", "Alpha", "https://x/a", now=datetime(2026, 11, 3, 9, 0))

    body = await _read("kos://query/notes-by-date/2026-11-03")

    assert body["date"] == "2026-11-03"
    assert body["note_count"] == 1


async def test_kos_query_notes_lists_note_metadata(tmp_path, monkeypatch):
    from core import notes

    monkeypatch.setattr(notes, "NOTES_DIR", tmp_path)
    saved = notes.save_note("b", "Alpha", "https://x/a")

    body = await _read("kos://query/notes")

    assert [n["note_id"] for n in body["notes"]] == [saved.stem]


async def test_kos_query_briefs_lists_brief_metadata(tmp_path, monkeypatch):
    from core import briefs

    from tests.mcp.conftest import seed_brief

    monkeypatch.setattr(briefs, "BRIEFS_DIR", tmp_path)
    row = seed_brief(tmp_path)

    body = await _read("kos://query/briefs")

    assert [b["brief_id"] for b in body["briefs"]] == [row.brief_id]


async def test_kos_report_corpus_stats(
    corpus_path, chroma, sessions_path, tmp_path, monkeypatch
):
    from core import briefs, notes
    from knowledge import session_store, store

    monkeypatch.setattr(store, "DB_PATH", corpus_path)
    monkeypatch.setattr(session_store, "DB_PATH", sessions_path)
    monkeypatch.setattr(notes, "NOTES_DIR", tmp_path / "notes")
    monkeypatch.setattr(briefs, "BRIEFS_DIR", tmp_path / "briefs")

    body = await _read("kos://report/corpus-stats")

    assert body["articles"]["medium"] >= 1
    assert body["voice_sessions"]["total"] == 1


async def test_legacy_article_uri_still_checks_source(corpus_path, monkeypatch):
    """`article_resource` skips the source check only for source-free kos:// reads."""
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", corpus_path)
    monkeypatch.setattr(
        app._resources.article_resource,  # noqa: SLF001
        "__kwdefaults__",
        {
            **app._resources.article_resource.__kwdefaults__,
            "db_path": corpus_path,
        },  # noqa: SLF001
    )

    assert (await _read("article://medium/medium::aaa"))["id"] == "medium::aaa"
    assert (await _read("kos://piece/article/medium::aaa"))["id"] == "medium::aaa"
    with pytest.raises(McpError):
        await _read("article://the-batch/medium::aaa")


async def test_kos_view_extract_decodes_schema_argument(corpus_path, monkeypatch):
    from unittest.mock import AsyncMock, patch

    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", corpus_path)
    fake = type("R", (), {"text": json.dumps({"items": []}), "input_tokens": 1})()
    fake.output_tokens = 1

    with patch(
        "mcp_server._internal.extraction_cache.llm_call",
        new=AsyncMock(return_value=fake),
    ):
        body = await _read("kos://view/article/medium::aaa/extract/%63laims")

    assert body["schema"] == "claims"


async def test_every_search_knowledge_uri_resolves_through_client(
    corpus_path, chroma, sessions_path, session_id_seeded, tmp_path, monkeypatch
):
    """One piece per kind; every uri search_knowledge returns is a kos:// piece
    URI that reads back through the real client."""
    from unittest.mock import patch

    from core import notes
    from knowledge import session_store, store, wiki_pages
    from knowledge.vector_store import WikiHit
    from mcp_server import tools

    from tests.mcp.conftest import seed_chunk
    from tests.mcp.test_resources import _seed_wiki

    monkeypatch.setattr(store, "DB_PATH", corpus_path)
    monkeypatch.setattr(session_store, "DB_PATH", sessions_path)
    monkeypatch.setattr(notes, "NOTES_DIR", tmp_path / "notes")
    wiki = _seed_wiki(tmp_path)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    seed_chunk(
        chroma,
        "conversations",
        doc_id=session_id_seeded,
        text="agent evaluation talk",
        metadata={"title": "t", "source_ref": f"sessions:{session_id_seeded}"},
    )
    note = notes.save_note("agent evaluation note", "Evals", "https://x/e")
    seed_chunk(
        chroma,
        "notes",
        doc_id=note.stem,
        text="agent evaluation note",
        metadata={
            "title": "Evals",
            "source_ref": f"local:{note.name}",
            "content_date": note.stem[:10],
        },
    )
    wiki_hit = WikiHit(entity_id="e_ah", summary="agent", distance=0.1, title="AH")

    with patch("mcp_server.tools.vector_store.search_wiki", return_value=[wiki_hit]):
        out = tools.search_knowledge(query="agent evaluation", db_path=corpus_path)

    kinds = {item["kind"] for item in out["items"]}
    assert kinds == {"article", "session", "note", "wiki"}
    for item in out["items"]:
        assert item["uri"].startswith(f"kos://piece/{item['kind']}/"), item["uri"]
        assert await _read(item["uri"])


async def test_kos_view_article_full_returns_whole_body(corpus_path, monkeypatch):
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", corpus_path)

    body = await _read("kos://view/article/medium::aaa/full")

    assert body["id"] == "medium::aaa"
    assert body["content"].startswith("## Body")


async def test_every_prompt_uri_resolves_through_client(
    corpus_path, sessions_path, session_id_seeded, monkeypatch
):
    """Prompts name URIs for the CLI to read; each must open as written."""
    import re

    from unittest.mock import AsyncMock, patch

    from knowledge import session_store, store
    from mcp_server import prompts

    monkeypatch.setattr(store, "DB_PATH", corpus_path)
    monkeypatch.setattr(session_store, "DB_PATH", sessions_path)
    msgs = prompts.deep_dive(article_id="medium::aaa", db_path=corpus_path)
    msgs += prompts.extract_session_todos(
        session_id=session_id_seeded, db_path=sessions_path
    )
    found = re.findall(r"kos://\S+", "\n".join(m["content"] for m in msgs))
    uris = [u.rstrip(",.;)") for u in found if not u.endswith("/")]
    fake = type("R", (), {"text": json.dumps({"items": []}), "input_tokens": 1})()
    fake.output_tokens = 1

    assert len(uris) == 5
    with patch(
        "mcp_server._internal.extraction_cache.llm_call",
        new=AsyncMock(return_value=fake),
    ):
        for uri in uris:
            assert await _read(uri), uri
