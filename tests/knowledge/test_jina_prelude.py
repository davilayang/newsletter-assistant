from datetime import date

from knowledge.fetcher.jina import _parse_jina_date, _parse_prelude

_FULL_PRELUDE = """\
Title: My Great Article

URL Source: https://example.com/article

Published Time: 2026-05-08T00:14:25.000Z

Markdown Content:
# My Great Article

Some body text here.
"""

_PARTIAL_TITLE_ONLY = """\
Title: Only Title Here

Markdown Content:
# H1 body
"""

_NO_MARKER = "Just raw content without the Markdown Content marker present anywhere."

_PRELUDE_ONLY = """\
Title: Ghost

URL Source: https://ghost.example.com

Published Time: 2026-05-01T12:00:00Z

Markdown Content:
   \n   \n
"""


def test_parses_full_prelude() -> None:
    fields, body = _parse_prelude(_FULL_PRELUDE)
    assert fields["Title"] == "My Great Article"
    assert fields["URL Source"] == "https://example.com/article"
    assert fields["Published Time"] == "2026-05-08T00:14:25.000Z"
    assert body.startswith("# My Great Article")


def test_marker_absent_returns_raw_unchanged() -> None:
    fields, body = _parse_prelude(_NO_MARKER)
    assert fields == {}
    assert body == _NO_MARKER


def test_partial_keys_title_only() -> None:
    fields, body = _parse_prelude(_PARTIAL_TITLE_ONLY)
    assert fields["Title"] == "Only Title Here"
    assert "URL Source" not in fields
    assert "Published Time" not in fields
    assert body.startswith("# H1 body")


def test_body_marker_stripped_with_trailing_newlines() -> None:
    raw = "Title: T\n\nMarkdown Content:\n\n\n# H1 starts here\n"
    _, body = _parse_prelude(raw)
    assert body.startswith("# H1 starts here")


def test_published_time_iso8601_parses() -> None:
    assert _parse_jina_date("2026-05-08T00:14:25.000Z") == date(2026, 5, 8)


def test_published_time_rfc2822_parses() -> None:
    assert _parse_jina_date("Sat, 02 May 2026 08:22:12 GMT") == date(2026, 5, 2)


def test_published_time_garbage_returns_none() -> None:
    assert _parse_jina_date("yesterday") is None


def test_published_time_empty_returns_none() -> None:
    assert _parse_jina_date("") is None
