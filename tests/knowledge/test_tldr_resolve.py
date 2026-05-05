# tests/knowledge/test_tldr_resolve.py
# Tests for TLDR shortlink resolution (resolve_shortlinks / _resolve_one).

from unittest.mock import MagicMock, patch

from knowledge.parsers.data_models import SubscriptionItemRef
from knowledge.parsers.tldr import _resolve_one, resolve_shortlinks

# ---------------------------------------------------------------------------
# _resolve_one
# ---------------------------------------------------------------------------


class TestResolveOne:
    """Unit tests for _resolve_one."""

    @patch("knowledge.parsers.tldr.httpx.head")
    def test_resolves_shortlink(self, mock_head: MagicMock) -> None:
        """A 302 with Location header returns the resolved URL."""
        mock_resp = MagicMock()
        mock_resp.headers = {"location": "https://example.com/article?utm_source=tldr"}
        mock_head.return_value = mock_resp

        result = _resolve_one("https://links.tldrnewsletter.com/abc123")

        assert result == "https://example.com/article"
        mock_head.assert_called_once_with(
            "https://links.tldrnewsletter.com/abc123",
            follow_redirects=False,
            timeout=5,
        )

    @patch("knowledge.parsers.tldr.httpx.head")
    def test_strips_trailing_slash(self, mock_head: MagicMock) -> None:
        """Trailing slash on the resolved URL is removed."""
        mock_resp = MagicMock()
        mock_resp.headers = {"location": "https://example.com/article/"}
        mock_head.return_value = mock_resp

        result = _resolve_one("https://links.tldrnewsletter.com/abc123")
        assert result == "https://example.com/article"

    def test_passthrough_non_shortlink(self) -> None:
        """Non-shortlink URLs are returned unchanged without any network call."""
        url = "https://example.com/article"
        assert _resolve_one(url) == url

    @patch("knowledge.parsers.tldr.httpx.head", side_effect=Exception("timeout"))
    def test_fallback_on_failure(self, mock_head: MagicMock) -> None:
        """On network failure, returns the original shortlink URL."""
        url = "https://links.tldrnewsletter.com/abc123"
        assert _resolve_one(url) == url

    @patch("knowledge.parsers.tldr.httpx.head")
    def test_no_location_header(self, mock_head: MagicMock) -> None:
        """If the response has no Location header, returns original URL."""
        mock_resp = MagicMock()
        mock_resp.headers = {}
        mock_head.return_value = mock_resp

        url = "https://links.tldrnewsletter.com/abc123"
        assert _resolve_one(url) == url


# ---------------------------------------------------------------------------
# resolve_shortlinks
# ---------------------------------------------------------------------------


class TestResolveShortlinks:
    """Unit tests for resolve_shortlinks."""

    @patch("knowledge.parsers.tldr._resolve_one")
    def test_mixed_urls(self, mock_resolve: MagicMock) -> None:
        """Only shortlink URLs are resolved; others pass through."""
        mock_resolve.return_value = "https://real-article.com/post"

        listings = [
            SubscriptionItemRef(
                url="https://links.tldrnewsletter.com/aaa",
                title="Article A",
                snippet="Snippet A",
            ),
            SubscriptionItemRef(
                url="https://example.com/already-real",
                title="Article B",
                snippet="Snippet B",
            ),
            SubscriptionItemRef(
                url="https://links.tldrnewsletter.com/bbb",
                title="Article C",
                snippet="Snippet C",
            ),
        ]

        result = resolve_shortlinks(listings)

        # Only shortlinks should be passed to _resolve_one
        assert mock_resolve.call_count == 2

        # Shortlink URLs resolved
        assert result[0].url == "https://real-article.com/post"
        assert result[2].url == "https://real-article.com/post"
        # Non-shortlink unchanged
        assert result[1].url == "https://example.com/already-real"

        # Metadata preserved
        assert result[0].title == "Article A"
        assert result[0].snippet == "Snippet A"
        assert result[2].title == "Article C"

    def test_no_shortlinks_returns_unchanged(self) -> None:
        """If no shortlinks are present, returns the list unchanged."""
        listings = [
            SubscriptionItemRef(url="https://example.com/a", title="A", snippet=""),
            SubscriptionItemRef(url="https://github.com/b", title="B", snippet=""),
        ]

        result = resolve_shortlinks(listings)

        assert result == listings

    @patch("knowledge.parsers.tldr._resolve_one")
    def test_empty_list(self, mock_resolve: MagicMock) -> None:
        """Empty input returns empty output."""
        result = resolve_shortlinks([])
        assert result == []
        mock_resolve.assert_not_called()
