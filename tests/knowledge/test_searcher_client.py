"""knowledge.searcher_client: kp's `POST /v1/search` (search contract v2)."""

import json

import httpx
import pytest

from knowledge import searcher_client


def _client(handler) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://kp-searcher"
    )


def _ok_body() -> dict:
    return {
        "contract_version": 2,
        "status": "ok",
        "lanes": {"corpus": {"outcome": "ok", "candidates": 1, "returned": 1}},
        "items": [],
        "trace": {},
    }


def test_search_sends_a_v2_request_and_returns_the_response() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_ok_body())

    resp = searcher_client.search(
        "rag",
        caller="voice",
        k_per_source={"corpus": 5},
        client=_client(handler),
    )

    assert seen["path"] == "/v1/search"
    assert seen["body"] == {
        "contract_version": 2,
        "query": "rag",
        "caller": "voice",
        "k_per_source": {"corpus": 5},
    }
    assert resp["status"] == "ok"


def test_a_429_raises_search_busy() -> None:
    client = _client(lambda r: httpx.Response(429, json={"detail": "search is busy"}))
    with pytest.raises(searcher_client.SearchBusy):
        searcher_client.search("rag", caller="mcp", client=client)


def test_a_transport_failure_raises_search_unavailable_not_busy() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no route")

    with pytest.raises(searcher_client.SearchUnavailable) as raised:
        searcher_client.search("rag", caller="voice", client=_client(handler))
    assert not isinstance(raised.value, searcher_client.SearchBusy)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={**_ok_body(), "contract_version": 1}),
    ],
)
def test_an_unusable_reply_raises_search_unavailable(response) -> None:
    client = _client(lambda r: response)
    with pytest.raises(searcher_client.SearchUnavailable):
        searcher_client.search("rag", caller="voice", client=client)
