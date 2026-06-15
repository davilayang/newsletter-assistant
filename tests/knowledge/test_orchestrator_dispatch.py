"""Orchestrator dispatch tests — service-backed kinds vs NA-local cascade.

Mocks the store + the service client; exercises the dispatch decision and
its tier-override soft guard. No live network.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from knowledge.fetcher.data_models import FetchResult
from knowledge.fetcher.orchestrator import (
    _SERVICE_BACKED_KINDS,
    fetch_and_cache,
    tiers_for_url,
)


@pytest.fixture(autouse=True)
def _bypass_store(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    """Stub the orchestrator's store-side calls so tests don't hit SQLite.

    Returns a dict of mocks for assertion convenience.
    """
    mocks: dict[str, MagicMock] = {
        "get_by_id": MagicMock(return_value=None),
        "get_by_url": MagicMock(return_value=None),
        "touch": MagicMock(),
        "upsert": MagicMock(),
        "make_id": MagicMock(side_effect=lambda src, url: f"{src}::{url}"),
    }
    monkeypatch.setattr(
        "knowledge.fetcher.orchestrator.store.get_content_by_id",
        mocks["get_by_id"],
    )
    monkeypatch.setattr(
        "knowledge.fetcher.orchestrator.store.get_content_by_url",
        mocks["get_by_url"],
    )
    monkeypatch.setattr(
        "knowledge.fetcher.orchestrator.store.touch_content", mocks["touch"]
    )
    monkeypatch.setattr(
        "knowledge.fetcher.orchestrator.store.upsert_content_result", mocks["upsert"]
    )
    monkeypatch.setattr(
        "knowledge.fetcher.orchestrator.store.make_content_id", mocks["make_id"]
    )
    return mocks


def test_service_backed_kinds_constant() -> None:
    """Lock in the cutover set so accidental edits surface in CI."""
    assert _SERVICE_BACKED_KINDS == frozenset(
        {"arxiv", "web", "youtube", "pdf", "medium", "facebook", "podcast"}
    )


def test_tiers_for_url_empty_for_service_kinds() -> None:
    assert tiers_for_url("https://arxiv.org/abs/2401.12345") == []
    assert tiers_for_url("https://example.com/article") == []
    assert tiers_for_url("https://www.youtube.com/watch?v=abc12345678") == []


def test_tiers_for_url_is_empty_for_all_kinds() -> None:
    """Every URL kind is service-backed; caller tier list is always empty."""
    assert tiers_for_url("https://example.com/episode.mp3") == []
    assert tiers_for_url("https://arxiv.org/abs/1234.56789") == []


@patch("knowledge.fetcher.orchestrator._fetch_via_service_sync")
def test_arxiv_dispatches_via_service(
    mock_svc: MagicMock, _bypass_store: dict[str, MagicMock]
) -> None:
    mock_svc.return_value = FetchResult(
        content="# Paper\nbody",
        title="Paper",
        author="Smith",
        fetch_tier="pymupdf4llm",
        etag="etag1",
    )

    content = fetch_and_cache(
        "https://arxiv.org/abs/2401.12345",
        tiers=[],
        content_origin="ad_hoc",
    )

    assert content == "# Paper\nbody"
    mock_svc.assert_called_once()
    kwargs = mock_svc.call_args.kwargs
    assert kwargs["url"] == "https://arxiv.org/abs/2401.12345"
    assert kwargs["kind"] == "arxiv"

    upsert = _bypass_store["upsert"]
    upsert.assert_called_once()
    upsert_kwargs = upsert.call_args.kwargs
    assert upsert_kwargs["source_key"] == "arxiv"
    assert upsert_kwargs["title"] == "Paper"
    assert upsert_kwargs["fetch_tier"] == "pymupdf4llm"
    assert upsert_kwargs["scrape_status"] == "full"


@patch("knowledge.fetcher.orchestrator._fetch_via_service_sync")
def test_web_dispatches_via_service_with_tier_override_warn(
    mock_svc: MagicMock,
    _bypass_store: dict[str, MagicMock],
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_svc.return_value = FetchResult(
        content="hello world", fetch_tier="jina", etag="x"
    )

    with caplog.at_level("WARNING", logger="knowledge.fetcher.orchestrator"):
        content = fetch_and_cache(
            "https://example.com/article",
            tiers=["jina", "tavily"],  # legacy caller tier list
            content_origin="ad_hoc",
        )

    assert content == "hello world"
    mock_svc.assert_called_once()
    warns = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    # Service-handled tier names in the caller list get dropped with a WARN
    # in `_resolve_named_tiers` before service dispatch runs.
    assert any(
        "tier 'jina' is service-handled" in m for m in warns
    ), f"missing tier-override warn for 'jina'; got: {warns}"
    assert any(
        "tier 'tavily' is service-handled" in m for m in warns
    ), f"missing tier-override warn for 'tavily'; got: {warns}"


@patch("knowledge.fetcher.orchestrator._fetch_via_service_sync")
def test_service_unreachable_persists_empty_row(
    mock_svc: MagicMock, _bypass_store: dict[str, MagicMock]
) -> None:
    from knowledge.fetcher.service_client import ServiceUnreachable

    mock_svc.side_effect = ServiceUnreachable("connection refused")

    content = fetch_and_cache(
        "https://arxiv.org/abs/2401.12345", tiers=[], content_origin="ad_hoc"
    )

    assert content == ""
    upsert = _bypass_store["upsert"]
    upsert_kwargs = upsert.call_args.kwargs
    assert upsert_kwargs["scrape_status"] == "snippet_only"
    assert upsert_kwargs["fetch_tier"] is None


def test_cache_hit_short_circuits_service(
    _bypass_store: dict[str, MagicMock],
) -> None:
    cached = MagicMock()
    cached.content_id = "arxiv::https://arxiv.org/abs/2401.12345"
    cached.content_md = "cached body"
    _bypass_store["get_by_id"].return_value = cached

    with patch("knowledge.fetcher.orchestrator._fetch_via_service_sync") as mock_svc:
        content = fetch_and_cache(
            "https://arxiv.org/abs/2401.12345",
            tiers=[],
            content_origin="ad_hoc",
        )

    assert content == "cached body"
    mock_svc.assert_not_called()
    _bypass_store["touch"].assert_called_once_with(cached.content_id)
    _bypass_store["upsert"].assert_not_called()
