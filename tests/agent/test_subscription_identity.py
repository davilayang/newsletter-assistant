from unittest.mock import MagicMock, patch

import pytest

from agent.subscriptions._identity import make_subscription_content_id
from knowledge.fetcher.data_models import FetchResult
from knowledge.fetcher.orchestrator import fetch_and_cache, normalize_url


def test_arxiv_pdf_and_abs_yield_same_id() -> None:
    pdf = make_subscription_content_id(
        "arxiv_sub", "https://arxiv.org/pdf/2510.26854v2.pdf"
    )
    abs_ = make_subscription_content_id("arxiv_sub", "https://arxiv.org/abs/2510.26854")
    assert pdf == abs_


def test_strips_query_and_fragment() -> None:
    with_extras = make_subscription_content_id(
        "medium", "https://example.com/post?utm_source=x#section"
    )
    bare = make_subscription_content_id("medium", "https://example.com/post")
    assert with_extras == bare


def test_youtube_preserves_v_param() -> None:
    with_t = make_subscription_content_id(
        "youtube_sub", "https://youtube.com/watch?v=abc&t=10"
    )
    bare_v = make_subscription_content_id(
        "youtube_sub", "https://youtube.com/watch?v=abc"
    )
    assert with_t == bare_v


@patch("knowledge.fetcher.orchestrator.store.touch_content")
@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
@patch("knowledge.fetcher.orchestrator._fetch_via_service_sync")
def test_matches_what_fetch_and_cache_writes(
    mock_svc: MagicMock,
    _mock_by_id: MagicMock,
    _mock_by_url: MagicMock,
    mock_upsert: MagicMock,
    _mock_touch: MagicMock,
) -> None:
    # Pin the contract: the helper's content_id is what fetch_and_cache writes,
    # so a caller can look up the row after fetch.
    url = "https://example.com/article?utm_source=x"
    source = "medium"

    mock_svc.return_value = FetchResult(content="x" * 1500, fetch_tier="jina")
    fetch_and_cache(url, tiers=[], source_key=source, content_origin="user")

    mock_svc.assert_called_once()
    # The orchestrator passes the normalised URL to the service client.
    assert mock_svc.call_args.kwargs["url"] == normalize_url(url)
    written_cid = mock_upsert.call_args.kwargs["content_id"]
    assert written_cid == make_subscription_content_id(source, url)


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-v"])
