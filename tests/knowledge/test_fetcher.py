# tests/knowledge/test_fetcher.py
# Unit tests for the tiered article fetcher.
# All HTTP calls are mocked — no network access required.

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

from knowledge.fetcher.data_models import FetchResult
from knowledge.fetcher.jina import fetch as _fetch_via_jina
from knowledge.fetcher.orchestrator import (
    fetch_and_cache,
    is_pdf_url,
    tiers_for_url,
)
from knowledge.fetcher.rapid_api import _medium_article_id
from knowledge.fetcher.rapid_api import fetch as _fetch_via_mediumapi
from knowledge.fetcher.youtube_api import _fetch_oembed

# ---------------------------------------------------------------------------
# _medium_article_id
# ---------------------------------------------------------------------------


def test_extract_article_id_standard() -> None:
    url = "https://medium.com/towards-data-science/build-a-rag-pipeline-abc1234567"
    assert _medium_article_id(url) == "abc1234567"


def test_extract_article_id_with_query_string() -> None:
    url = "https://medium.com/some-article-def98765ab?source=email"
    assert _medium_article_id(url) == "def98765ab"


def test_extract_article_id_with_trailing_slash() -> None:
    url = "https://medium.com/some-article-abc12345678/"
    assert _medium_article_id(url) == "abc12345678"


def test_extract_article_id_no_hex_suffix() -> None:
    url = "https://medium.com/towards-data-science/no-id-here"
    assert _medium_article_id(url) is None


def test_extract_article_id_too_short_hex() -> None:
    url = "https://medium.com/article-abc123"
    assert _medium_article_id(url) is None


# ---------------------------------------------------------------------------
# _fetch_via_jina — Tier 1
# ---------------------------------------------------------------------------

_VALID_CONTENT = "# Great Article\n\n" + ("x" * 1100)
_SHORT_CONTENT = "Too short"
_PAYWALL_CONTENT = "This story is only available to Medium members" + "x" * 1100


@patch("knowledge.fetcher.jina.httpx.get")
def test_jina_returns_valid_content(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, text=_VALID_CONTENT)
    result = _fetch_via_jina("https://medium.com/article-abc12345678")
    assert result.content == _VALID_CONTENT


@patch("knowledge.fetcher.jina.httpx.get")
def test_jina_returns_empty_on_short_content(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, text=_SHORT_CONTENT)
    assert _fetch_via_jina("https://medium.com/article-abc12345678").content == ""


@patch("knowledge.fetcher.jina.httpx.get")
def test_jina_returns_empty_on_paywall(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, text=_PAYWALL_CONTENT)
    assert _fetch_via_jina("https://medium.com/article-abc12345678").content == ""


@patch("knowledge.fetcher.jina.httpx.get")
def test_jina_skips_on_429(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=429, text="Rate limited")
    assert _fetch_via_jina("https://medium.com/article-abc12345678").content == ""


@patch("knowledge.fetcher.jina.httpx.get")
def test_jina_skips_on_5xx(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=503, text="Service unavailable")
    assert _fetch_via_jina("https://medium.com/article-abc12345678").content == ""


@patch("knowledge.fetcher.jina.httpx.get")
def test_jina_skips_on_timeout(mock_get: MagicMock) -> None:
    import httpx

    mock_get.side_effect = httpx.TimeoutException("timeout")
    assert _fetch_via_jina("https://medium.com/article-abc12345678").content == ""


@patch("knowledge.fetcher.jina.httpx.get")
def test_jina_records_error_on_429(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=429, text="Rate limited")
    result = _fetch_via_jina("https://medium.com/article-abc12345678")
    assert result.content == ""
    # Pin the exact canonical string documented in FetchResult's docstring
    # so any drift in the convention surfaces here.
    assert result.error == "HTTP 429 (rate limited)"


@patch("knowledge.fetcher.jina.httpx.get")
def test_jina_records_error_on_exception(mock_get: MagicMock) -> None:
    mock_get.side_effect = RuntimeError("connection reset")
    result = _fetch_via_jina("https://medium.com/article-abc12345678")
    assert result.content == ""
    assert "RuntimeError" in result.error
    assert "connection reset" in result.error


# ---------------------------------------------------------------------------
# _fetch_via_mediumapi — Tier 2
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.rapid_api.settings")
def test_mediumapi_raises_without_key(mock_settings: MagicMock) -> None:
    mock_settings.rapidapi_key = ""
    with pytest.raises(ValueError, match="RAPIDAPI_KEY"):
        _fetch_via_mediumapi("https://medium.com/article-abc12345678")


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_mediumapi_returns_valid_content(
    mock_settings: MagicMock, mock_get: MagicMock
) -> None:
    mock_settings.rapidapi_key = "test-key"
    mock_get.return_value = MagicMock(
        status_code=200,
        headers={"x-ratelimit-requests-remaining": "100"},
        json=MagicMock(return_value={"id": "abc12345678", "markdown": _VALID_CONTENT}),
    )
    result = _fetch_via_mediumapi("https://medium.com/article-abc12345678")
    assert result.content == _VALID_CONTENT


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_mediumapi_skipped_when_quota_zero(
    mock_settings: MagicMock, mock_get: MagicMock
) -> None:
    mock_settings.rapidapi_key = "test-key"
    mock_get.return_value = MagicMock(
        status_code=200,
        headers={"x-ratelimit-requests-remaining": "0"},
        json=MagicMock(return_value={"id": "abc12345678", "markdown": _VALID_CONTENT}),
    )
    assert _fetch_via_mediumapi("https://medium.com/article-abc12345678").content == ""


@patch("knowledge.fetcher.rapid_api.settings")
def test_mediumapi_skipped_when_no_article_id(mock_settings: MagicMock) -> None:
    mock_settings.rapidapi_key = "test-key"
    assert (
        _fetch_via_mediumapi("https://medium.com/towards-data-science/no-id").content
        == ""
    )


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_mediumapi_skipped_on_404(
    mock_settings: MagicMock, mock_get: MagicMock
) -> None:
    mock_settings.rapidapi_key = "test-key"
    mock_get.return_value = MagicMock(
        status_code=404,
        headers={"x-ratelimit-requests-remaining": "50"},
    )
    assert _fetch_via_mediumapi("https://medium.com/article-abc12345678").content == ""


# ---------------------------------------------------------------------------
# fetch_and_cache — unified fetch + cache
# ---------------------------------------------------------------------------


@contextmanager
def _patch_tier_fetchers(**named_results: FetchResult):
    """Inject MagicMock fetchers into _TIER_FETCHERS for the tier names given.

    Yields the mocks dict so tests can assert on call counts, e.g.
        with _patch_tier_fetchers(jina=FetchResult(...)) as patched:
            patched["jina"].assert_called_once_with(url)
    """
    mocks = {
        name: MagicMock(return_value=result) for name, result in named_results.items()
    }
    with patch.dict("knowledge.fetcher.orchestrator._TIER_FETCHERS", mocks):
        yield mocks


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_jina_success_no_escalation(
    mock_get_cached: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    url = "https://medium.com/article-abc12345678"
    with _patch_tier_fetchers(
        jina=FetchResult(content=_VALID_CONTENT), rapidapi=FetchResult()
    ) as patched:
        result = fetch_and_cache(url, tiers=["jina", "rapidapi"])

    assert result == _VALID_CONTENT
    patched["jina"].assert_called_once_with(url)
    patched["rapidapi"].assert_not_called()
    mock_upsert.assert_called_once()
    assert mock_upsert.call_args.kwargs["scrape_status"] == "full"


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_escalates_to_tier2(
    mock_get_cached: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    url = "https://medium.com/article-abc12345678"
    with _patch_tier_fetchers(
        jina=FetchResult(), rapidapi=FetchResult(content=_VALID_CONTENT)
    ) as patched:
        result = fetch_and_cache(url, tiers=["jina", "rapidapi"])

    assert result == _VALID_CONTENT
    patched["jina"].assert_called_once_with(url)
    patched["rapidapi"].assert_called_once_with(url)


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_all_tiers_fail(
    mock_get_cached: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    url = "https://medium.com/article-abc12345678"
    with _patch_tier_fetchers(jina=FetchResult(), rapidapi=FetchResult()):
        result = fetch_and_cache(url, tiers=["jina", "rapidapi"])

    assert result == ""
    mock_upsert.assert_called_once()
    assert mock_upsert.call_args.kwargs["scrape_status"] == "snippet_only"


@patch("knowledge.fetcher.orchestrator.store.touch_content")
@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id")
def test_fetch_and_cache_cache_hit_touches_cached_row(
    mock_get_by_id: MagicMock,
    mock_get_by_url: MagicMock,
    mock_upsert: MagicMock,
    mock_touch: MagicMock,
) -> None:
    cached = MagicMock()
    cached.content_id = "arxiv::https://arxiv.org/abs/2510.26854"
    cached.content_md = "cached content"
    mock_get_by_id.return_value = cached

    result = fetch_and_cache(
        "https://arxiv.org/abs/2510.26854",
        tiers=["arxiv", "jina"],
    )

    assert result == "cached content"
    mock_touch.assert_called_once_with(cached.content_id)
    mock_get_by_url.assert_not_called()
    mock_upsert.assert_not_called()


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_aggregates_per_tier_errors(
    mock_get_cached: MagicMock,
    mock_upsert: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When all tiers fail, the final 'all tiers failed' log includes per-tier reasons."""
    import logging

    url = "https://medium.com/article-abc12345678"
    with _patch_tier_fetchers(
        jina=FetchResult(error="HTTP 429 (rate limited)"),
        rapidapi=FetchResult(error="HTTP 403"),
    ):
        with caplog.at_level(logging.WARNING, logger="knowledge.fetcher.orchestrator"):
            fetch_and_cache(url, tiers=["jina", "rapidapi"])

    summary_lines = [
        r.message for r in caplog.records if "all tiers failed" in r.message
    ]
    assert summary_lines, "expected an 'all tiers failed' log line"
    summary = summary_lines[0]
    assert "jina=HTTP 429" in summary
    assert "rapidapi=HTTP 403" in summary


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_attributes_tier_that_raises(
    mock_get_cached: MagicMock,
    mock_upsert: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The orchestrator's safety-net `except` (when a tier raises instead of
    returning a FetchResult) preserves attribution: the exception class name
    and message land in the per-tier summary."""
    import logging

    url = "https://medium.com/article-abc12345678"
    raising_jina = MagicMock(side_effect=RuntimeError("boom"))
    with patch.dict(
        "knowledge.fetcher.orchestrator._TIER_FETCHERS",
        {"jina": raising_jina, "rapidapi": MagicMock(return_value=FetchResult())},
    ):
        with caplog.at_level(logging.WARNING, logger="knowledge.fetcher.orchestrator"):
            fetch_and_cache(url, tiers=["jina", "rapidapi"])

    summary_lines = [
        r.message for r in caplog.records if "all tiers failed" in r.message
    ]
    assert summary_lines, "expected an 'all tiers failed' log line"
    assert "jina=RuntimeError: boom" in summary_lines[0]


@patch("knowledge.fetcher.orchestrator.store.touch_content")
@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id")
def test_fetch_and_cache_returns_cached(
    mock_get_cached: MagicMock,
    mock_upsert: MagicMock,
    mock_touch: MagicMock,
) -> None:
    url = "https://medium.com/article-abc12345678"
    mock_get_cached.return_value = MagicMock(
        content_md=_VALID_CONTENT,
        content_id="medium::https://medium.com/article-abc12345678",
    )

    result = fetch_and_cache(url, tiers=["jina"])

    assert result == _VALID_CONTENT
    mock_touch.assert_called_once()
    mock_upsert.assert_not_called()


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_passes_metadata(
    mock_get_cached: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    url = "https://medium.com/article-abc12345678"
    with _patch_tier_fetchers(jina=FetchResult(content=_VALID_CONTENT)):
        fetch_and_cache(
            url,
            tiers=["jina"],
            title="My Article",
            author="Alice",
            source_key="medium",
        )

    call_kwargs = mock_upsert.call_args.kwargs
    assert call_kwargs["title"] == "My Article"
    assert call_kwargs["author"] == "Alice"
    assert call_kwargs["source_key"] == "medium"
    assert call_kwargs["scrape_status"] == "full"


# ---------------------------------------------------------------------------
# YouTube oEmbed — _fetch_oembed
# ---------------------------------------------------------------------------

_OEMBED_RESPONSE = {
    "title": "Rick Astley - Never Gonna Give You Up",
    "author_name": "Rick Astley",
    "author_url": "https://www.youtube.com/@RickAstleyYT",
}


@patch("knowledge.fetcher.youtube_api.httpx.get")
def test_fetch_oembed_success(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(
        status_code=200, json=MagicMock(return_value=_OEMBED_RESPONSE)
    )
    data = _fetch_oembed("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert data["title"] == "Rick Astley - Never Gonna Give You Up"
    assert data["author_name"] == "Rick Astley"


@patch("knowledge.fetcher.youtube_api.httpx.get")
def test_fetch_oembed_returns_empty_on_404(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=404)
    assert _fetch_oembed("https://www.youtube.com/watch?v=invalid") == {}


@patch("knowledge.fetcher.youtube_api.httpx.get")
def test_fetch_oembed_returns_empty_on_exception(mock_get: MagicMock) -> None:
    mock_get.side_effect = Exception("network error")
    assert _fetch_oembed("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == {}


# ---------------------------------------------------------------------------
# youtube_api.fetch — exception severity branching
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_factory,expected_level,expected_class_in_error",
    [
        # Expected dead end → INFO
        (
            lambda vid: __import__("youtube_transcript_api").TranscriptsDisabled(vid),
            "INFO",
            "TranscriptsDisabled",
        ),
        # Systemic block → WARNING
        (
            lambda vid: __import__("youtube_transcript_api").IpBlocked(vid),
            "WARNING",
            "IpBlocked",
        ),
        (
            lambda vid: __import__("youtube_transcript_api").RequestBlocked(vid),
            "WARNING",
            "RequestBlocked",
        ),
        # Per-video unavailable → WARNING
        (
            lambda vid: __import__("youtube_transcript_api").AgeRestricted(vid),
            "WARNING",
            "AgeRestricted",
        ),
        (
            lambda vid: __import__("youtube_transcript_api").VideoUnavailable(vid),
            "WARNING",
            "VideoUnavailable",
        ),
        # Unknown → ERROR
        (lambda vid: RuntimeError("network exploded"), "ERROR", "RuntimeError"),
    ],
)
@patch("knowledge.fetcher.youtube_api._fetch_oembed", return_value={})
@patch("knowledge.fetcher.youtube_api._build_api")
def test_youtube_fetch_severity_branching(
    mock_build_api: MagicMock,
    mock_oembed: MagicMock,
    exc_factory: object,
    expected_level: str,
    expected_class_in_error: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Each YouTube exception class must log at the documented severity and
    populate FetchResult.error with the class name. Locks in the contract
    so future refactors can't silently collapse the branches."""
    import logging

    from knowledge.fetcher.youtube_api import fetch as _fetch_via_youtube

    video_id = "dQw4w9WgXcQ"
    mock_api = MagicMock()
    mock_api.fetch.side_effect = exc_factory(video_id)  # type: ignore[operator]
    mock_build_api.return_value = mock_api

    with caplog.at_level(logging.INFO, logger="knowledge.fetcher.youtube_api"):
        result = _fetch_via_youtube(f"https://www.youtube.com/watch?v={video_id}")

    assert result.content == ""
    assert expected_class_in_error in result.error
    levels = [r.levelname for r in caplog.records]
    assert (
        expected_level in levels
    ), f"expected {expected_level} log for {expected_class_in_error}, got {levels}"


# ---------------------------------------------------------------------------
# fetch_and_cache — FetchResult metadata integration
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_unpacks_fetch_result_metadata(
    mock_get_by_id: MagicMock,
    mock_get_by_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    fetch_result = FetchResult(
        content="transcript text",
        title="Never Gonna Give You Up",
        author="Rick Astley",
    )
    with _patch_tier_fetchers(youtube_captions=fetch_result):
        fetch_and_cache(url, tiers=["youtube_captions"], source_key="youtube")

    call_kwargs = mock_upsert.call_args.kwargs
    assert call_kwargs["title"] == "Never Gonna Give You Up"
    assert call_kwargs["author"] == "Rick Astley"


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_fetch_result_preserves_caller_metadata(
    mock_get_by_id: MagicMock,
    mock_get_by_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """When caller already provides title/author, FetchResult metadata is ignored."""
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    fetch_result = FetchResult(
        content="transcript text",
        title="oEmbed Title",
        author="oEmbed Author",
    )
    with _patch_tier_fetchers(youtube_captions=fetch_result):
        fetch_and_cache(
            url,
            tiers=["youtube_captions"],
            title="Custom Title",
            author="Custom Author",
            source_key="youtube",
        )

    call_kwargs = mock_upsert.call_args.kwargs
    assert call_kwargs["title"] == "Custom Title"
    assert call_kwargs["author"] == "Custom Author"


# ---------------------------------------------------------------------------
# Cycle 0 — FetchResult.content_date + orchestrator merge
# ---------------------------------------------------------------------------


def test_fetch_result_has_content_date_field() -> None:
    from datetime import date

    r = FetchResult(content="x", content_date=date(2026, 5, 1))
    assert r.content_date == date(2026, 5, 1)


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_propagates_tier_content_date(
    mock_get_by_id: MagicMock,
    mock_get_by_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    from datetime import date

    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    with _patch_tier_fetchers(
        youtube_captions=FetchResult(
            content="transcript", content_date=date(2026, 5, 1)
        )
    ):
        fetch_and_cache(url, tiers=["youtube_captions"], source_key="youtube")

    assert mock_upsert.call_args.kwargs["content_date"] == date(2026, 5, 1)


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_caller_content_date_wins(
    mock_get_by_id: MagicMock,
    mock_get_by_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    from datetime import date

    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    with _patch_tier_fetchers(
        youtube_captions=FetchResult(
            content="transcript", content_date=date(2026, 5, 1)
        )
    ):
        fetch_and_cache(
            url,
            tiers=["youtube_captions"],
            source_key="youtube",
            content_date=date(2026, 4, 1),
        )

    assert mock_upsert.call_args.kwargs["content_date"] == date(2026, 4, 1)


# ---------------------------------------------------------------------------
# tiers_for_url — URL kind → ordered tier list
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://medium.com/x/y-abc123", ["jina", "rapidapi"]),
        ("https://towardsdatascience.com/x-abc123", ["jina", "rapidapi"]),
        ("https://arxiv.org/abs/2605.08538", ["arxiv", "jina"]),
        ("https://arxiv.org/pdf/2605.08538v2.pdf", ["arxiv", "jina"]),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", ["youtube_captions"]),
        ("https://youtu.be/dQw4w9WgXcQ", ["youtube_captions"]),
        ("https://feed.example.com/episode-1.mp3", ["groq_whisper"]),
        (
            "https://www.facebook.com/share/p/abc",
            ["facebook_scraper_api4", "facebook_scraper3"],
        ),
        # Generic web → fixed [jina, tavily].
        ("https://generic-blog.example/post", ["jina", "tavily"]),
        # Generic PDF → pdf tier
        ("https://example.com/whitepaper.pdf", ["pdf"]),
        ("https://EXAMPLE.com/PAPER.PDF", ["pdf"]),
    ],
)
def test_tiers_for_url_dispatches_by_url_kind(url: str, expected: list[str]) -> None:
    assert tiers_for_url(url) == expected


def test_tiers_for_url_returns_fresh_list_each_call() -> None:
    """Caller mutation must not bleed into the module-level registry."""
    a = tiers_for_url("https://arxiv.org/abs/2605.08538")
    a.append("mutation")
    b = tiers_for_url("https://arxiv.org/abs/2605.08538")
    assert "mutation" not in b


# ---------------------------------------------------------------------------
# fetch_and_cache — pdf tier routing
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_fetch_and_cache_pdf_routes_through_pdf_fetcher(
    mock_get_by_id: MagicMock,
    mock_get_by_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    url = "https://example.com/whitepaper.pdf"
    with _patch_tier_fetchers(pdf=FetchResult(content="# md")) as patched:
        result = fetch_and_cache(url, tiers=tiers_for_url(url))

    assert result == "# md"
    patched["pdf"].assert_called_once_with(url)
    call_kwargs = mock_upsert.call_args.kwargs
    assert call_kwargs["source_key"] == "pdf"
    assert call_kwargs["fetch_tier"] == "pdf"
    assert call_kwargs["scrape_status"] == "full"


# ---------------------------------------------------------------------------
# is_pdf_url
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://example.com/doc.pdf", True),
        ("https://example.com/DOC.PDF", True),
        ("https://example.com/doc.pdf?download=1", True),
        ("https://example.com/doc.pdf#section", True),
        ("https://example.com/article", False),
        ("https://example.com/", False),
        ("not a url", False),
    ],
)
def test_is_pdf_url(url: str, expected: bool) -> None:
    assert is_pdf_url(url) is expected
