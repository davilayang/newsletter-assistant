# tests/knowledge/test_extract_client.py
# The source-kind mapping NA sends to kp's `POST /v1/extract`.
#
# kp does not validate `content_type` — the value goes into the article
# envelope and its prompts branch on it, so an unmapped source does not error,
# it just makes every prompt read the content as prose. A transcript read as
# prose is the failure this mapping exists to prevent, and it is silent, so it
# is asserted here rather than trusted.

import pytest

from knowledge.fetcher.extract_client import content_type_for_source
from knowledge.fetcher.orchestrator import source_key_for_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # 11 characters — a shorter id is not recognised as a video at all.
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
        ("https://example.com/episode.mp3", "file_audio"),
        ("https://arxiv.org/abs/2401.00001", "arxiv"),
        ("https://example.com/paper.pdf", "file_pdf"),
        ("https://medium.com/@someone/a-post-123abc", "medium"),
        ("https://www.facebook.com/some/post", "facebook"),
        ("https://example.com/a-blog-post", "article"),
    ],
)
def test_each_url_kind_reaches_its_kp_content_type(url: str, expected: str) -> None:
    """One URL per kind `source_key_for_url` recognises, through to the value
    kp's prompts branch on. Spoken audio and PDFs are the ones that matter:
    both would be read as prose under the fallback."""
    assert content_type_for_source(source_key_for_url(url)) == expected


def test_an_unknown_source_falls_back_to_article() -> None:
    """Right for an unrecognised web source, and the reason the kinds that are
    not prose are mapped explicitly above."""
    assert content_type_for_source("something_new") == "article"
    assert content_type_for_source(None) == "article"


def test_the_mapping_is_lowercase() -> None:
    """kp keys its per-task extraction cache on this value, so `YouTube` and
    `youtube` are distinct entries against identical content. kp's own stored
    values are lowercase."""
    from knowledge.fetcher.extract_client import _CONTENT_TYPE_BY_SOURCE

    for key, value in _CONTENT_TYPE_BY_SOURCE.items():
        assert key == key.lower()
        assert value == value.lower()
