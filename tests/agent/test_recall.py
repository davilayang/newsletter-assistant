# tests/agent/test_recall.py
#
# Async wiring tests for the recall tool — mock the search seams + fetch + the
# session.say sink, assert the lanes flow through and degrade correctly. The
# tool is a livekit FunctionTool; `_func` is the underlying coroutine.

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent.tools import knowledge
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
