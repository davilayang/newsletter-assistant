from datetime import date
from unittest.mock import MagicMock, patch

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
