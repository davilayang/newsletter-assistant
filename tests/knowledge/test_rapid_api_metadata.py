from datetime import date
from unittest.mock import MagicMock, patch

from knowledge.fetcher.rapid_api import _fetch_medium_og_metadata
from knowledge.fetcher.rapid_api import fetch as rapidapi_fetch

_VALID_MD = "# Article\n\n" + ("x" * 1100)
_GOOD_HEADERS = {"x-ratelimit-requests-remaining": "100"}


def _mock_resp(data: dict) -> MagicMock:
    return MagicMock(
        status_code=200,
        headers=_GOOD_HEADERS,
        json=MagicMock(return_value=data),
    )


# ---------------------------------------------------------------------------
# Cycle 3 — title
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_fetch_populates_title_from_response(
    mock_settings: MagicMock, mock_get: MagicMock
) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp({"markdown": _VALID_MD, "title": "Real Title"})
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.title == "Real Title"


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_fetch_no_title_in_response(
    mock_settings: MagicMock, mock_get: MagicMock
) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp({"markdown": _VALID_MD})
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.title == ""


# ---------------------------------------------------------------------------
# Cycle 4 — author (dict and string shapes)
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_author_object_shape(mock_settings: MagicMock, mock_get: MagicMock) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp(
        {"markdown": _VALID_MD, "author": {"name": "John Smith"}}
    )
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.author == "John Smith"


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_author_string_shape(mock_settings: MagicMock, mock_get: MagicMock) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp({"markdown": _VALID_MD, "author": "John Smith"})
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.author == "John Smith"


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_author_object_with_only_username(
    mock_settings: MagicMock, mock_get: MagicMock
) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp(
        {"markdown": _VALID_MD, "author": {"username": "jsmith"}}
    )
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.author == "jsmith"


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_no_author_in_response(mock_settings: MagicMock, mock_get: MagicMock) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp({"markdown": _VALID_MD})
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.author == ""


# ---------------------------------------------------------------------------
# Cycle 5 — content_date
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_published_at_iso8601(mock_settings: MagicMock, mock_get: MagicMock) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp(
        {"markdown": _VALID_MD, "published_at": "2026-03-01T20:25:03Z"}
    )
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.content_date == date(2026, 3, 1)


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_published_at_unix_int(mock_settings: MagicMock, mock_get: MagicMock) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp(
        {"markdown": _VALID_MD, "published_at": 1741810000}
    )
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    # 1741810000 = 2025-03-12 (UTC) — verify with: datetime.utcfromtimestamp(1741810000)
    assert result.content_date == date(2025, 3, 12)


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_published_at_missing(mock_settings: MagicMock, mock_get: MagicMock) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp({"markdown": _VALID_MD})
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.content_date is None


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_published_at_garbage(mock_settings: MagicMock, mock_get: MagicMock) -> None:
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp(
        {"markdown": _VALID_MD, "published_at": "not-a-date"}
    )
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.content_date is None


# ---------------------------------------------------------------------------
# OG metadata fallback — _fetch_medium_og_metadata + integration
# ---------------------------------------------------------------------------

_MEDIUM_HTML = """\
<!doctype html><html><head>
<meta property="og:title" content="My Article Title"/>
<meta name="author" content="Jane Smith"/>
<meta property="article:published_time" content="2026-05-04T14:48:48.278Z"/>
</head><body></body></html>
"""

_MEDIUM_HTML_NO_AUTHOR = """\
<!doctype html><html><head>
<meta property="og:title" content="Title Only"/>
<meta property="article:published_time" content="2026-03-01T10:00:00Z"/>
</head><body></body></html>
"""


@patch("knowledge.fetcher.rapid_api.httpx.get")
def test_fetch_medium_og_metadata_extracts_all_fields(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, text=_MEDIUM_HTML)
    title, author, pub = _fetch_medium_og_metadata(
        "https://medium.com/article-abc12345678"
    )
    assert title == "My Article Title"
    assert author == "Jane Smith"
    assert pub == "2026-05-04T14:48:48.278Z"


@patch("knowledge.fetcher.rapid_api.httpx.get")
def test_fetch_medium_og_metadata_partial_fields(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, text=_MEDIUM_HTML_NO_AUTHOR)
    title, author, pub = _fetch_medium_og_metadata(
        "https://medium.com/article-abc12345678"
    )
    assert title == "Title Only"
    assert author == ""
    assert pub == "2026-03-01T10:00:00Z"


@patch("knowledge.fetcher.rapid_api.httpx.get")
def test_fetch_medium_og_metadata_returns_empty_on_4xx(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=403, text="")
    assert _fetch_medium_og_metadata("https://medium.com/x") == ("", "", "")


@patch("knowledge.fetcher.rapid_api.httpx.get")
def test_fetch_medium_og_metadata_returns_empty_on_exception(
    mock_get: MagicMock,
) -> None:
    import httpx as _httpx

    mock_get.side_effect = _httpx.TimeoutException("timeout")
    assert _fetch_medium_og_metadata("https://medium.com/x") == ("", "", "")


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_fetch_supplements_missing_api_metadata_from_og(
    mock_settings: MagicMock, mock_get: MagicMock
) -> None:
    """API returns only id+markdown; OG fallback fills title/author/date."""
    mock_settings.rapidapi_key = "key"
    mock_get.side_effect = [
        # First call: RapidAPI — no metadata
        _mock_resp({"markdown": _VALID_MD}),
        # Second call: direct Medium page — OG tags present
        MagicMock(status_code=200, text=_MEDIUM_HTML),
    ]
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.title == "My Article Title"
    assert result.author == "Jane Smith"
    assert result.content_date == date(2026, 5, 4)


@patch("knowledge.fetcher.rapid_api.httpx.get")
@patch("knowledge.fetcher.rapid_api.settings")
def test_fetch_api_metadata_wins_over_og(
    mock_settings: MagicMock, mock_get: MagicMock
) -> None:
    """When the API returns metadata, OG fallback is not called."""
    mock_settings.rapidapi_key = "key"
    mock_get.return_value = _mock_resp(
        {"markdown": _VALID_MD, "title": "API Title", "author": "API Author"}
    )
    result = rapidapi_fetch("https://medium.com/article-abc12345678")
    assert result.title == "API Title"
    assert result.author == "API Author"
    # Only one httpx.get call (no OG fetch)
    assert mock_get.call_count == 1
