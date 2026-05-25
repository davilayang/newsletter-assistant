"""Tests for the facebook-scraper3 fallback fetcher tier."""

from unittest.mock import MagicMock, patch

from knowledge.fetcher.facebook_scraper3 import (
    _extract_pfbid,
    _format_post_markdown,
    fetch,
)

# --- pfbid extraction ----------------------------------------------------


def test_extract_pfbid_from_canonical_url():
    url = (
        "https://www.facebook.com/100049332366091/posts/"
        "pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l"
    )
    assert _extract_pfbid(url) == (
        "pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l"
    )


def test_extract_pfbid_handles_username_url():
    url = (
        "https://www.facebook.com/0xSojalSec/posts/pfbid04KTWEM9Rri6Wg3oLRBF5FUUvfPebQ6"
    )
    assert _extract_pfbid(url) == "pfbid04KTWEM9Rri6Wg3oLRBF5FUUvfPebQ6"


def test_extract_pfbid_returns_none_on_share_url():
    """Older /share/p/<token> URLs don't carry pfbid — tier must skip cleanly."""
    url = "https://www.facebook.com/share/p/abcXYZ123"
    assert _extract_pfbid(url) is None


# --- markdown formatting -------------------------------------------------


def test_format_post_markdown_with_full_payload():
    results = {
        "message": "RIP be specific in your prompts.",
        "author": {"name": "Md Ismail Sojal"},
        "timestamp": 1747083000,
        "url": "https://www.facebook.com/0xSojalSec/posts/pfbid02xx...",
    }
    md = _format_post_markdown(results)
    assert "Md Ismail Sojal" in md
    assert "RIP be specific in your prompts." in md
    assert "Source: https://www.facebook.com/0xSojalSec/posts/pfbid02xx..." in md
    # Timestamp should appear as an ISO date string.
    assert "2026-" in md or "2025-" in md


def test_format_post_markdown_handles_missing_fields():
    md = _format_post_markdown({})
    assert isinstance(md, str)


# --- fetch() -------------------------------------------------------------


@patch("knowledge.fetcher.facebook_scraper3.settings")
def test_fetch_returns_error_when_key_missing(mock_settings):
    mock_settings.rapidapi_key = ""
    result = fetch("https://www.facebook.com/foo/posts/pfbid02xxAAA")
    assert result.content == ""
    assert "RAPIDAPI_KEY" in result.error


@patch("knowledge.fetcher.facebook_scraper3.settings")
def test_fetch_returns_error_when_no_pfbid(mock_settings):
    """No pfbid in URL → tier returns error, orchestrator records skip."""
    mock_settings.rapidapi_key = "test-key"
    result = fetch("https://www.facebook.com/share/p/xyz")
    assert result.content == ""
    assert "pfbid" in result.error


@patch("knowledge.fetcher.facebook_scraper3.httpx.get")
@patch("knowledge.fetcher.facebook_scraper3.settings")
def test_fetch_returns_full_body_on_200(mock_settings, mock_get):
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"x-ratelimit-requests-remaining": "99"}
    mock_resp.json.return_value = {
        "results": {
            "post_id": "1516029586718106",
            "message": "Full post body via the fallback tier.",
            "author": {"name": "Test Author"},
            "timestamp": 1747083000,
            "url": "https://www.facebook.com/foo/posts/pfbid02xxAAA",
        }
    }
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/pfbid02xxAAA")
    assert "Full post body" in result.content
    assert result.author == "Test Author"
    # Title is the first body line, not the poster name — see api4 test for
    # the rationale. Extraction reconciles contents.title later.
    assert result.title == "Full post body via the fallback tier."
    assert result.error == ""

    # Verify post_id (not URL) was passed.
    _, kwargs = mock_get.call_args
    assert kwargs["params"] == {"post_id": "pfbid02xxAAA"}


@patch("knowledge.fetcher.facebook_scraper3.httpx.get")
@patch("knowledge.fetcher.facebook_scraper3.settings")
def test_fetch_title_uses_first_body_line_only(mock_settings, mock_get):
    """Multi-line message → title is just the first line, stripped."""
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"x-ratelimit-requests-remaining": "99"}
    mock_resp.json.return_value = {
        "results": {
            "message": "Punchy first line.\n\nA longer second paragraph below.",
            "author": {"name": "Some Poster"},
        }
    }
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/pfbid02xxAAA")
    assert result.title == "Punchy first line."
    assert result.author == "Some Poster"


@patch("knowledge.fetcher.facebook_scraper3.httpx.get")
@patch("knowledge.fetcher.facebook_scraper3.settings")
def test_fetch_title_truncated_to_120_chars(mock_settings, mock_get):
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"x-ratelimit-requests-remaining": "99"}
    long_line = "b" * 200
    mock_resp.json.return_value = {
        "results": {
            "message": long_line,
            "author": {"name": "X"},
        }
    }
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/pfbid02xxAAA")
    assert len(result.title) == 120
    assert result.title == "b" * 120


@patch("knowledge.fetcher.facebook_scraper3.httpx.get")
@patch("knowledge.fetcher.facebook_scraper3.settings")
def test_fetch_returns_error_on_429(mock_settings, mock_get):
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 429
    mock_resp.headers = {"x-ratelimit-requests-remaining": "0"}
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/pfbid02xxAAA")
    assert "429" in result.error or "quota" in result.error


@patch("knowledge.fetcher.facebook_scraper3.httpx.get")
@patch("knowledge.fetcher.facebook_scraper3.settings")
def test_fetch_returns_error_on_empty_body(mock_settings, mock_get):
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"x-ratelimit-requests-remaining": "99"}
    mock_resp.json.return_value = {"results": {"message": "", "author": {}}}
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/pfbid02xxAAA")
    assert result.content == ""
    assert "empty" in result.error.lower()
