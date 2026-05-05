# tests/knowledge/test_rss_fetcher.py
# Unit tests for the RSS feed HTTP fetcher.
# All HTTP calls are mocked — no network access required.

from unittest.mock import MagicMock, patch

import httpx
import pytest

from knowledge.fetcher.rss import _USER_AGENT, fetch_feed


@patch("knowledge.fetcher.rss.httpx.Client")
def test_fetch_feed_returns_xml(mock_client_cls: MagicMock) -> None:
    """fetch_feed returns the response text on success."""
    xml = "<rss><channel><title>Test</title></channel></rss>"
    mock_resp = MagicMock(text=xml)
    mock_resp.raise_for_status = MagicMock()
    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.get.return_value = mock_resp
    mock_client_cls.return_value = mock_client

    result = fetch_feed("https://example.com/feed.xml")

    assert result == xml


@patch("knowledge.fetcher.rss.httpx.Client")
def test_fetch_feed_sends_user_agent(mock_client_cls: MagicMock) -> None:
    """User-Agent header must be set on every request."""
    mock_resp = MagicMock(text="<rss/>")
    mock_resp.raise_for_status = MagicMock()
    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.get.return_value = mock_resp
    mock_client_cls.return_value = mock_client

    fetch_feed("https://example.com/feed.xml")

    _, kwargs = mock_client.get.call_args
    assert kwargs.get("headers", {}).get("User-Agent") == _USER_AGENT


@patch("knowledge.fetcher.rss.httpx.Client")
def test_fetch_feed_raises_on_http_error(mock_client_cls: MagicMock) -> None:
    """A 500 response must propagate as an httpx error."""
    mock_resp = MagicMock()
    mock_resp.raise_for_status.side_effect = httpx.HTTPStatusError(
        "500 Internal Server Error",
        request=MagicMock(),
        response=MagicMock(status_code=500),
    )
    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.get.return_value = mock_resp
    mock_client_cls.return_value = mock_client

    with pytest.raises(httpx.HTTPStatusError):
        fetch_feed("https://example.com/feed.xml")


@patch("knowledge.fetcher.rss.httpx.Client")
def test_fetch_feed_uses_custom_timeout(mock_client_cls: MagicMock) -> None:
    """Timeout kwarg must be forwarded to the httpx.Client constructor."""
    mock_resp = MagicMock(text="<rss/>")
    mock_resp.raise_for_status = MagicMock()
    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.get.return_value = mock_resp
    mock_client_cls.return_value = mock_client

    fetch_feed("https://example.com/feed.xml", timeout=30.0)

    mock_client_cls.assert_called_once_with(follow_redirects=True, timeout=30.0)
