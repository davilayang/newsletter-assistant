"""MCP `search_knowledge`: one request to kp's searcher, today's tool output."""

import pytest

from knowledge import searcher_client
from mcp_server import tools


def _item(kind: str, id_: str, rank: int, **kw) -> dict:
    return {
        "uri": f"kos://piece/{kind}/{id_}",
        "kind": kind,
        "title": kw.get("title", f"{kind} {id_}"),
        "author": None,
        "date": None,
        "url": None,
        "summary": kw.get("summary"),
        "passages": kw.get("passages", [f"chunk of {id_}"]),
        "meta": {},
        "matched_by": [
            {"query": "q", "lane": kind, "method": "dense", "rank": rank, "score": 0.9}
        ],
    }


def _response(*items: dict, status: str = "ok") -> dict:
    return {
        "contract_version": 2,
        "status": status,
        "lanes": {},
        "items": list(items),
        "trace": {},
    }


@pytest.fixture()
def searcher(monkeypatch: pytest.MonkeyPatch):
    calls: list[dict] = []
    reply: dict = {"value": _response()}

    def fake(query, **kw):
        calls.append({"query": query, **kw})
        if isinstance(reply["value"], Exception):
            raise reply["value"]
        return reply["value"]

    monkeypatch.setattr(searcher_client, "search", fake)
    return calls, reply


def test_search_knowledge_asks_the_searcher_with_mcp_settings(searcher) -> None:
    calls, _ = searcher
    tools.search_knowledge(query="agent evaluation", k=7, since="2026-10-01")
    assert calls == [
        {
            "query": "agent evaluation",
            "caller": "mcp",
            "k": 7,
            "sources": sorted(tools._VALID_SOURCES),
            "since": "2026-10-01",
            "deadline_ms": 60000,
        }
    ]


def test_search_knowledge_keeps_the_first_k_items_in_the_tool_shape(searcher) -> None:
    _, reply = searcher
    reply["value"] = _response(
        _item("corpus", "c1", 1, title="A"),
        _item("wiki", "w1", 1, passages=[], summary="wiki summary"),
        _item("note", "n1", 1),
    )
    out = tools.search_knowledge(query="x", k=2)
    assert out == {
        "items": [
            {
                "uri": "kos://piece/corpus/c1",
                "score": 0.9,
                "title": "A",
                "snippet": "chunk of c1",
                "kind": "corpus",
            },
            {
                "uri": "kos://piece/wiki/w1",
                "score": 0.9,
                "title": "wiki w1",
                "snippet": "wiki summary",
                "kind": "wiki",
            },
        ],
        "cursor": None,
        "total_estimate": 2,
    }


def test_search_knowledge_caps_k_at_50(searcher) -> None:
    calls, _ = searcher
    tools.search_knowledge(query="x", k=999)
    assert calls[0]["k"] == 50


def test_search_knowledge_invalid_source_raises(searcher) -> None:
    with pytest.raises(ValueError, match="unknown sources"):
        tools.search_knowledge(query="x", sources=["bogus"])


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (searcher_client.SearchBusy("busy"), "search is busy"),
        (searcher_client.SearchUnavailable("down"), "search is unavailable"),
    ],
)
def test_search_knowledge_reports_a_failed_search_as_an_error(
    searcher, error, message
) -> None:
    _, reply = searcher
    reply["value"] = error
    with pytest.raises(RuntimeError, match=message):
        tools.search_knowledge(query="x")


def test_search_knowledge_reports_an_unavailable_answer_as_an_error(searcher) -> None:
    _, reply = searcher
    reply["value"] = _response(status="unavailable")
    with pytest.raises(RuntimeError, match="search is unavailable"):
        tools.search_knowledge(query="x")
