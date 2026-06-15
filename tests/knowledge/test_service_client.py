"""Unit tests for knowledge.fetcher.service_client.

Covers the HTTP wire mapping → FetchResult, timeout/error mapping to
exception types, and the sync thread-local wrapper. No live network.
"""

from __future__ import annotations

import httpx
import pytest

from knowledge.fetcher.service_client import (
    ServiceFetchFailed,
    ServiceUnreachable,
    _fetch_via_service_sync,
    fetch_via_service,
)


def _ok_payload(**overrides: object) -> dict:
    base = {
        "markdown": "# Title\n\nbody " * 50,
        "kind": "arxiv",
        "canonical_url": "https://arxiv.org/abs/1234.5678",
        "tier_used": "pymupdf4llm",
        "fetched_at": "2026-06-15T22:00:00Z",
        "cache_hit": False,
        "etag": "abc123etag",
        "tier_log": [{"tier": "pymupdf4llm", "status": 200, "chars": 5000}],
        "metadata": {"title": "Hello", "author": "Smith", "content_date": "2026-01-01"},
    }
    base.update(overrides)
    return base


def _build_client(transport: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, base_url="http://kp-fetcher:8000")


@pytest.mark.asyncio
async def test_fetch_via_service_maps_200_to_fetchresult() -> None:
    payload = _ok_payload()

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/v1/fetch"
        body = req.read().decode()
        assert "arxiv.org/abs/1234.5678" in body
        return httpx.Response(200, json=payload)

    async with _build_client(httpx.MockTransport(handler)) as client:
        r = await fetch_via_service(
            client, url="https://arxiv.org/abs/1234.5678", kind="arxiv"
        )

    assert r.content == payload["markdown"]
    assert r.title == "Hello"
    assert r.author == "Smith"
    assert r.content_date is not None
    assert r.etag == "abc123etag"
    assert r.tier_log == payload["tier_log"]
    assert r.error == ""


@pytest.mark.asyncio
async def test_fetch_via_service_502_raises_retryable() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            502,
            json={
                "type": "https://fetcher/errors/upstream-failure",
                "title": "All tiers failed",
                "status": 502,
                "code": "UPSTREAM_FAILURE",
                "retryable": True,
                "tier_log": [{"tier": "jina", "error_kind": "empty"}],
            },
        )

    async with _build_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ServiceFetchFailed) as exc:
            await fetch_via_service(client, url="https://example.com/x")
    assert exc.value.retryable is True
    assert exc.value.status == 502


@pytest.mark.asyncio
async def test_fetch_via_service_504_raises_retryable() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            504,
            json={"status": 504, "code": "UPSTREAM_TIMEOUT", "retryable": True},
        )

    async with _build_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ServiceFetchFailed) as exc:
            await fetch_via_service(client, url="https://example.com/x")
    assert exc.value.retryable is True


@pytest.mark.asyncio
async def test_fetch_via_service_422_raises_nonretryable() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={"status": 422, "code": "UNSUPPORTED_KIND", "retryable": False},
        )

    async with _build_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ServiceFetchFailed) as exc:
            await fetch_via_service(client, url="ftp://nope")
    assert exc.value.retryable is False


@pytest.mark.asyncio
async def test_fetch_via_service_timeout_maps_to_retryable() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timeout", request=req)

    async with _build_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ServiceFetchFailed) as exc:
            await fetch_via_service(client, url="https://example.com/x")
    assert exc.value.retryable is True


@pytest.mark.asyncio
async def test_fetch_via_service_connect_error_raises_unreachable() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=req)

    async with _build_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ServiceUnreachable):
            await fetch_via_service(client, url="https://example.com/x")


def test_sync_wrapper_returns_fetchresult(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sync wrapper uses a thread-local httpx.Client (not asyncio.run)."""
    payload = _ok_payload(kind="web", tier_used="jina")

    def transport_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    from knowledge.fetcher import service_client as sc

    real_client_cls = httpx.Client

    def fake_client(*args: object, **kwargs: object) -> httpx.Client:
        return real_client_cls(
            transport=httpx.MockTransport(transport_handler),
            base_url="http://kp-fetcher:8000",
        )

    monkeypatch.setattr(sc.httpx, "Client", fake_client)
    sc._reset_thread_local_client_for_tests()

    r = _fetch_via_service_sync(url="https://example.com/page", kind="web")
    assert r.content == payload["markdown"]
    assert r.etag == payload["etag"]
