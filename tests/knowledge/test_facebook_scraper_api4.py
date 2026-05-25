"""Tests for the facebook-scraper-api4 fetcher tier."""

from unittest.mock import MagicMock, patch

from knowledge.fetcher.facebook_scraper_api4 import (
    _format_post_markdown,
    fetch,
    is_facebook_url,
)

# --- URL classification ---------------------------------------------------


def test_is_facebook_url_matches_canonical_domains():
    assert is_facebook_url("https://www.facebook.com/foo/posts/123")
    assert is_facebook_url("https://facebook.com/foo/posts/123")
    assert is_facebook_url("https://m.facebook.com/foo/posts/123")
    assert is_facebook_url("https://fb.com/foo/posts/123")
    assert is_facebook_url("https://fb.watch/abc123")


def test_is_facebook_url_matches_subdomains():
    """Real-world variants that appear in user-pasted URLs."""
    assert is_facebook_url("https://mbasic.facebook.com/foo/posts/123")
    assert is_facebook_url("https://web.facebook.com/foo/posts/123")
    assert is_facebook_url("https://l.facebook.com/redirect?u=...")
    assert is_facebook_url("https://business.facebook.com/foo/posts/123")


def test_is_facebook_url_rejects_non_facebook():
    assert not is_facebook_url("https://medium.com/article")
    assert not is_facebook_url("https://twitter.com/user/status/123")
    assert not is_facebook_url("https://facebook.example.com")  # spoof anchored
    assert not is_facebook_url("https://notfacebook.com/foo")  # spoof bare
    assert not is_facebook_url("not a url")


# --- Markdown formatting --------------------------------------------------


def test_format_post_markdown_includes_body_and_author():
    post = {
        "values": {
            "text": "RIP be specific in your prompts.",
            "publish_time": "2026-05-12T22:49:10Z",
            "shared_post_details": {"name": "Md Ismail Sojal"},
        },
        "details": {
            "post_link": "https://www.facebook.com/foo/posts/123",
        },
    }
    md = _format_post_markdown(post)
    assert "Md Ismail Sojal" in md
    assert "2026-05-12T22:49:10Z" in md
    assert "RIP be specific in your prompts." in md
    assert "Source: https://www.facebook.com/foo/posts/123" in md


def test_format_post_markdown_handles_missing_fields():
    """Empty values dict should still produce something rather than crash."""
    md = _format_post_markdown({})
    # No body, no metadata — just empty/short string.
    assert isinstance(md, str)


# --- fetch() ---------------------------------------------------------------


@patch("knowledge.fetcher.facebook_scraper_api4.settings")
def test_fetch_returns_error_when_key_missing(mock_settings):
    mock_settings.rapidapi_key = ""
    result = fetch("https://www.facebook.com/foo/posts/123")
    assert result.content == ""
    assert "RAPIDAPI_KEY" in result.error


@patch("knowledge.fetcher.facebook_scraper_api4.httpx.get")
@patch("knowledge.fetcher.facebook_scraper_api4.settings")
def test_fetch_returns_full_body_on_200(mock_settings, mock_get):
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"x-ratelimit-requests-remaining": "99"}
    mock_resp.json.return_value = [
        {
            "values": {
                "text": "Full post body that Jina would have truncated.",
                "publish_time": "2026-05-12T22:49:10Z",
                "shared_post_details": {"name": "Test Author"},
            },
            "details": {"post_link": "https://www.facebook.com/foo/posts/123"},
        }
    ]
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/123")
    assert "Full post body" in result.content
    assert result.author == "Test Author"
    # Title is the first line of the post body, NOT the poster name — the
    # poster name belongs in `author` only. FB posts have no native title;
    # the body's opening line is the closest stand-in. Extraction will
    # later overwrite contents.title via apply_topic_diff.
    assert result.title == "Full post body that Jina would have truncated."
    assert result.error == ""

    # Verify the right param name was used.
    _, kwargs = mock_get.call_args
    assert kwargs["params"] == {"link": "https://www.facebook.com/foo/posts/123"}


@patch("knowledge.fetcher.facebook_scraper_api4.httpx.get")
@patch("knowledge.fetcher.facebook_scraper_api4.settings")
def test_fetch_title_uses_first_body_line_only(mock_settings, mock_get):
    """Multi-line body → title is just the first line, stripped."""
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"x-ratelimit-requests-remaining": "99"}
    mock_resp.json.return_value = [
        {
            "values": {
                "text": "First line — the title-worthy bit.\n\nSecond paragraph body, much longer.",
                "shared_post_details": {"name": "Some Poster"},
            },
            "details": {},
        }
    ]
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/123")
    assert result.title == "First line — the title-worthy bit."
    assert result.author == "Some Poster"


@patch("knowledge.fetcher.facebook_scraper_api4.httpx.get")
@patch("knowledge.fetcher.facebook_scraper_api4.settings")
def test_fetch_title_truncated_to_120_chars(mock_settings, mock_get):
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"x-ratelimit-requests-remaining": "99"}
    long_line = "a" * 200
    mock_resp.json.return_value = [
        {
            "values": {
                "text": long_line,
                "shared_post_details": {"name": "X"},
            },
            "details": {},
        }
    ]
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/123")
    assert len(result.title) == 120
    assert result.title == "a" * 120


@patch("knowledge.fetcher.facebook_scraper_api4.httpx.get")
@patch("knowledge.fetcher.facebook_scraper_api4.settings")
def test_fetch_returns_error_on_429(mock_settings, mock_get):
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 429
    mock_resp.headers = {"x-ratelimit-requests-remaining": "0"}
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/123")
    assert "429" in result.error or "quota" in result.error


@patch("knowledge.fetcher.facebook_scraper_api4.httpx.get")
@patch("knowledge.fetcher.facebook_scraper_api4.settings")
def test_fetch_returns_error_on_empty_body(mock_settings, mock_get):
    """Some posts (deleted, private) return 200 with no text — surface as error."""
    mock_settings.rapidapi_key = "test-key"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"x-ratelimit-requests-remaining": "99"}
    mock_resp.json.return_value = [{"values": {"text": ""}, "details": {}}]
    mock_get.return_value = mock_resp

    result = fetch("https://www.facebook.com/foo/posts/123")
    assert result.content == ""
    assert "empty" in result.error.lower()
