from datetime import date
from unittest.mock import MagicMock, patch

from knowledge.fetcher.jina import fetch as jina_fetch

# Enough chars to pass is_valid_content's _MIN_CONTENT_CHARS=1000 gate
_BODY = "# Real Article\n\n" + ("x" * 1100)

_PRELUDE_BODY = (
    "Title: Real Article\n\n"
    "URL Source: https://example.com/article\n\n"
    "Published Time: 2026-05-08T00:14:25.000Z\n\n"
    "Markdown Content:\n" + _BODY
)

_NO_MARKER_BODY = "# No prelude here\n\n" + ("x" * 1100)

# Prelude bulk pushes total length past the 1000-char gate; body after
# "Markdown Content:" is whitespace only — exercises the empty-body guard.
_PRELUDE_ONLY_BODY = (
    "Title: Ghost\n\n"
    "URL Source: https://ghost.example.com\n\n"
    "Published Time: 2026-05-01T12:00:00Z\n\n"
    "Extra-Padding: " + ("x" * 1000) + "\n\n"
    "Markdown Content:\n"
    "   \n   \n"
)


@patch("knowledge.fetcher.jina.httpx.get")
def test_fetch_populates_title_and_content_date(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, text=_PRELUDE_BODY)
    result = jina_fetch("https://example.com/article")
    assert result.title == "Real Article"
    assert result.content_date == date(2026, 5, 8)
    assert not result.content.startswith("Title:")
    assert "# Real Article" in result.content


@patch("knowledge.fetcher.jina.httpx.get")
def test_fetch_without_prelude_falls_back_cleanly(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, text=_NO_MARKER_BODY)
    result = jina_fetch("https://example.com/article")
    assert result.title == ""
    assert result.content_date is None
    assert result.content == _NO_MARKER_BODY


@patch("knowledge.fetcher.jina.httpx.get")
def test_fetch_prelude_with_empty_body_returns_error(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, text=_PRELUDE_ONLY_BODY)
    result = jina_fetch("https://example.com/article")
    assert result.content == ""
    assert result.error == "prelude with empty body"
