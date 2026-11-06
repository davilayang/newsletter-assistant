# tests/agent/test_recall.py
#
# Async wiring tests for the recall tool — mock the search seams + fetch + the
# session.say sink, assert the lanes flow through and degrade correctly. The
# tool is a livekit FunctionTool; `_func` is the underlying coroutine.

import sqlite3

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent.tools import knowledge
from knowledge.session_store import SessionRow
from knowledge.vector_store import SearchResult, WikiHit
from knowledge.wiki_pages import WikiPage

_recall = knowledge.recall._func


def _handle() -> SimpleNamespace:
    return SimpleNamespace(interrupted=False)


def _ctx() -> SimpleNamespace:
    return SimpleNamespace(
        session=SimpleNamespace(say=lambda *a, **k: _handle()),
        speech_handle=MagicMock(),
    )


def _wiki_page() -> WikiPage:
    return WikiPage(
        entity_id="e_abc",
        title="Kimi K2.5",
        entity_type="concept",
        summary="Kimi K2.5 is an open-source LLM with a 256K token context window.",
        num_sources=5,
        related=[],
        sources=["medium::https://example.com/a"],
    )


@pytest.fixture()
def no_episodic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(knowledge.vector_store, "search", lambda *a, **k: [])
    monkeypatch.setattr(knowledge.vector_store, "enrich_articles", lambda r, **k: r)
    monkeypatch.setattr(
        knowledge.vector_store, "search_conversations", lambda *a, **k: []
    )
    monkeypatch.setattr(knowledge.vector_store, "search_notes", lambda *a, **k: [])
    monkeypatch.setattr(knowledge.vector_store, "search_briefings", lambda *a, **k: [])
    monkeypatch.setattr(knowledge.session_store, "get_session", lambda sid: None)


async def test_recall_includes_wiki_section(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    monkeypatch.setattr(
        knowledge.vector_store,
        "search_wiki",
        lambda *a, **k: [WikiHit(entity_id="e_abc", summary="s", distance=0.1)],
    )
    monkeypatch.setattr(
        knowledge.wiki_pages, "fetch_entity", lambda eid, ph=None: _wiki_page()
    )

    out = await _recall(_ctx(), "kimi")

    assert "From your knowledge base" in out
    assert "Kimi K2.5" in out


async def test_recall_skips_pruned_wiki_hit(monkeypatch: pytest.MonkeyPatch) -> None:
    # FM1: search returns a hit but its page was pruned/removed since indexing
    # (fetch_entity -> None). Must not crash; episodic hits still surface.
    monkeypatch.setattr(
        knowledge.vector_store,
        "search_wiki",
        lambda *a, **k: [WikiHit(entity_id="e_gone", summary="s", distance=0.1)],
    )
    monkeypatch.setattr(knowledge.wiki_pages, "fetch_entity", lambda eid, ph=None: None)
    monkeypatch.setattr(
        knowledge.vector_store,
        "search",
        lambda *a, **k: [
            SearchResult(chunk="a passage about kimi", distance=0.2, title="Kimi post")
        ],
    )
    monkeypatch.setattr(knowledge.vector_store, "enrich_articles", lambda r, **k: r)
    monkeypatch.setattr(
        knowledge.vector_store, "search_conversations", lambda *a, **k: []
    )
    monkeypatch.setattr(knowledge.vector_store, "search_notes", lambda *a, **k: [])
    monkeypatch.setattr(knowledge.vector_store, "search_briefings", lambda *a, **k: [])

    out = await _recall(_ctx(), "kimi")

    assert "From your knowledge base" not in out
    assert "Kimi post" in out


async def test_recall_wiki_unavailable_returns_episodic_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM3: no wiki collection / adapter degraded -> search_wiki []. Output is
    # episodic-only, no error.
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    monkeypatch.setattr(
        knowledge.vector_store,
        "search",
        lambda *a, **k: [
            SearchResult(chunk="a passage", distance=0.2, title="Some post")
        ],
    )
    monkeypatch.setattr(knowledge.vector_store, "enrich_articles", lambda r, **k: r)
    monkeypatch.setattr(
        knowledge.vector_store, "search_conversations", lambda *a, **k: []
    )
    monkeypatch.setattr(knowledge.vector_store, "search_notes", lambda *a, **k: [])
    monkeypatch.setattr(knowledge.vector_store, "search_briefings", lambda *a, **k: [])

    out = await _recall(_ctx(), "anything")

    assert "From your knowledge base" not in out
    assert "Some post" in out


async def test_recall_speaks_filler_once_per_turn(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    # Chained recall calls inside one assistant turn share a speech handle;
    # the filler must not repeat between them.
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    said: list[str] = []
    turn = MagicMock()
    ctx = SimpleNamespace(
        session=SimpleNamespace(
            say=lambda text, **k: (said.append(text), _handle())[1]
        ),
        speech_handle=turn,
    )

    await _recall(ctx, "lyft evals: what was left")
    second = await _recall(ctx, "lyft evals: unreached topics")

    assert said == ["Let me check what you've read on this."]
    assert second.startswith("Nothing found")


async def test_recall_speaks_filler_again_on_next_turn(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    said: list[str] = []
    session = SimpleNamespace(say=lambda text, **k: (said.append(text), _handle())[1])

    await _recall(SimpleNamespace(session=session, speech_handle=MagicMock()), "a")
    await _recall(SimpleNamespace(session=session, speech_handle=MagicMock()), "b")

    assert said == ["Let me check what you've read on this."] * 2


async def test_recall_speaks_filler_again_after_an_interrupted_one(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    # A filler the user cut off was never heard, so it does not count as spoken.
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    said: list[str] = []

    def say(text: str, **k: object) -> SimpleNamespace:
        said.append(text)
        return SimpleNamespace(interrupted=True)

    ctx = SimpleNamespace(session=SimpleNamespace(say=say), speech_handle=MagicMock())

    await _recall(ctx, "lyft evals: what was left")
    await _recall(ctx, "lyft evals: unreached topics")

    assert said == ["Let me check what you've read on this."] * 2


def _conversation_hit(chunk: str, session_id: str = "s1") -> SearchResult:
    return SearchResult(
        chunk=chunk,
        distance=0.2,
        title="Lyft AI evaluations",
        source="conversation",
        session_id=session_id,
    )


def _session_row(sid: str, summary: str | None) -> SessionRow:
    return SessionRow(
        session_id=sid,
        started_at=datetime(2026, 10, 21, 7, 0, tzinfo=UTC),
        ended_at=None,
        summary=summary,
    )


async def test_recall_shows_a_past_conversation_as_its_date_and_full_summary_only(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    # The matched chunk is the nearest stored window of turns, not the part that
    # answers the question, so it is not shown; the session's summary is.
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    summary = "Covered Lyft's offline eval suite and user simulator. " + "y" * 400
    chunk = "<<<TURN role=user ts=2026-10-21T07:01:00>>>\nWhat about synthetic data?"
    monkeypatch.setattr(
        knowledge.vector_store,
        "search_conversations",
        lambda *a, **k: [_conversation_hit(chunk, session_id="s1")],
    )
    monkeypatch.setattr(
        knowledge.session_store, "get_session", lambda sid: _session_row(sid, summary)
    )

    out = await _recall(_ctx(), "lyft")

    assert (
        "[Past conversation, 2026-10-21. Summary only, not the full conversation]"
    ) in out
    assert f"Session summary: {summary}" in out
    assert "synthetic data" not in out


async def test_recall_shows_one_entry_per_past_conversation(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    monkeypatch.setattr(
        knowledge.vector_store,
        "search_conversations",
        lambda *a, **k: [
            _conversation_hit("first chunk", session_id="s1"),
            _conversation_hit("second chunk", session_id="s1"),
        ],
    )
    monkeypatch.setattr(
        knowledge.session_store,
        "get_session",
        lambda sid: _session_row(sid, "Covered Lyft's offline eval suite."),
    )

    out = await _recall(_ctx(), "lyft")

    assert out.count("Session summary:") == 1
    assert out.count("[Past conversation, 2026-10-21.") == 1


async def test_recall_drops_a_past_conversation_without_a_summary(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    # Without a summary the hit has nothing to answer from: its title is
    # "Session <id prefix>", and the matched chunk is never shown.
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    monkeypatch.setattr(
        knowledge.vector_store,
        "search_conversations",
        lambda *a, **k: [_conversation_hit("a chunk", session_id="gone")],
    )

    out = await _recall(_ctx(), "lyft")

    assert out.startswith("Nothing found")


async def test_recall_counts_the_entries_it_lists(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    monkeypatch.setattr(
        knowledge.vector_store,
        "search_conversations",
        lambda *a, **k: [
            _conversation_hit("first chunk", session_id="s1"),
            _conversation_hit("second chunk", session_id="s1"),
        ],
    )
    monkeypatch.setattr(
        knowledge.vector_store,
        "search",
        lambda *a, **k: [SearchResult(chunk="an article", distance=0.3, title="Post")],
    )
    monkeypatch.setattr(
        knowledge.session_store,
        "get_session",
        lambda sid: _session_row(sid, "Covered Lyft's offline eval suite."),
    )

    out = await _recall(_ctx(), "lyft")

    assert "Found 2 relevant passage(s)" in out


async def test_recall_survives_a_sessions_db_error(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    def locked(sid: str) -> SessionRow:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    monkeypatch.setattr(
        knowledge.vector_store,
        "search_conversations",
        lambda *a, **k: [_conversation_hit("a chunk", session_id="s1")],
    )
    monkeypatch.setattr(
        knowledge.vector_store,
        "search",
        lambda *a, **k: [SearchResult(chunk="an article", distance=0.3, title="Post")],
    )
    monkeypatch.setattr(knowledge.session_store, "get_session", locked)

    out = await _recall(_ctx(), "lyft")

    assert "Past conversation" not in out
    assert "an article" in out


async def test_recall_tags_an_article_with_its_content_id(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    monkeypatch.setattr(
        knowledge.vector_store,
        "search",
        lambda *a, **k: [
            SearchResult(
                chunk="RAG splits retrieval from generation",
                distance=0.2,
                content_id="medium::abc123",
                title="RAG patterns",
            )
        ],
    )

    out = await _recall(_ctx(), "rag architecture")

    assert "[content_id: medium::abc123]" in out


async def test_recall_leaves_an_article_without_a_content_id_untagged(
    monkeypatch: pytest.MonkeyPatch, no_episodic: None
) -> None:
    monkeypatch.setattr(knowledge.vector_store, "search_wiki", lambda *a, **k: [])
    monkeypatch.setattr(
        knowledge.vector_store,
        "search",
        lambda *a, **k: [SearchResult(chunk="a passage", distance=0.2, title="Post")],
    )

    out = await _recall(_ctx(), "anything")

    assert "Post" in out
    assert "content_id" not in out
