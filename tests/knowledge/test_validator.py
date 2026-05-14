"""Tests for the content validator + truncation detector."""

from knowledge.fetcher.validator import is_likely_truncated, is_valid_content


def test_is_valid_content_rejects_short():
    assert not is_valid_content("too short")


def test_is_valid_content_rejects_cloudflare_challenge():
    body = "Please enable javascript and cookies. " * 50
    assert not is_valid_content(body)


def test_is_valid_content_accepts_real_article():
    body = "Real article content with plenty of substance to read. " * 30
    assert is_valid_content(body)


def test_is_likely_truncated_catches_ellipsis_tail():
    """Body ending with '…' is the classic Jina/Tavily truncation signature."""
    body = "Long article body that gets cut off mid-flow somewhere…"
    assert is_likely_truncated(body)


def test_is_likely_truncated_catches_three_dots_tail():
    body = "Article body cut off mid-sentence..."
    assert is_likely_truncated(body)


def test_is_likely_truncated_catches_no_terminal_punctuation_on_long_body():
    """No `.!?` in a long-body tail = mid-flow cutoff."""
    long_body = "Body cut off in the middle of a thought somewhere with no end " * 10
    assert len(long_body) > 500
    assert is_likely_truncated(long_body)


def test_is_likely_truncated_passes_short_body_without_punctuation():
    """Short bodies (image captions, hot takes) may legitimately lack `.!?`
    and the trailing Source footer adds enough chars to fill the 200-char
    tail with no punctuation. Don't false-positive."""
    body = (
        "**Md Ismail Sojal**\n_2026-05-12T22:49:10Z_\n\n"
        "new shoes\n\n"
        "Source: https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRk"
    )
    assert len(body) < 500
    assert not is_likely_truncated(body)


def test_is_likely_truncated_passes_body_ending_with_url():
    """Real bodies end with URLs / footers all the time — must not false-positive
    just because the very last char is alphanumeric, when terminal punctuation
    appears earlier in the tail."""
    body = (
        "A complete thought ending in a period. "
        "Then a citation: https://example.com/path/abc123xyz"
    )
    assert not is_likely_truncated(body)


def test_is_likely_truncated_catches_see_more_marker():
    body = "Beginning of post text. See more"
    assert is_likely_truncated(body)


def test_is_likely_truncated_catches_login_wall():
    body = "Post preview snippet. Log in to continue reading the full content."
    assert is_likely_truncated(body)


def test_is_likely_truncated_passes_complete_article():
    """Real article ending with a period / paragraph should NOT trip the heuristic."""
    body = (
        "This is a complete article with a clear conclusion. The argument "
        "reaches its natural endpoint, and the author wraps things up "
        "with a proper closing sentence."
    )
    assert not is_likely_truncated(body)


def test_is_likely_truncated_handles_empty():
    assert not is_likely_truncated("")
