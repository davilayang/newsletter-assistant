# tests/knowledge/test_session_store_event_helpers.py
#
# Pure helpers shared by the live atomic writer and the backfill migration:
# classify a tool result into a quality_flag, and pull the canonical content_id
# out of a tool call's arguments/result.

from knowledge.session_store import classify_quality, extract_content_id


def test_classify_quality_error_wins() -> None:
    assert classify_quality("anything", is_error=True) == "error"


def test_classify_quality_none_result_is_unknown() -> None:
    assert classify_quality(None, is_error=False) == "unknown"


def test_classify_quality_partial_marker_is_truncated() -> None:
    res = "[content_id: x::y]\n[Partial Article Only (12,000 of 51,001 chars)."
    assert classify_quality(res, is_error=False) == "truncated"


def test_classify_quality_full_otherwise() -> None:
    assert classify_quality("# A complete article body", is_error=False) == "full"


def test_extract_content_id_from_arguments_url() -> None:
    args = '{"url":"https://links.tldrnewsletter.com/hiZkaI","source_key":"tldr_data"}'
    assert (
        extract_content_id(args, None)
        == "tldr_data::https://links.tldrnewsletter.com/hiZkaI"
    )


def test_extract_content_id_from_content_ids_list() -> None:
    args = '{"content_ids":["web::https://a.com/x","web::https://b.com/y"]}'
    assert extract_content_id(args, None) == "web::https://a.com/x"


def test_extract_content_id_from_singular_content_id() -> None:
    # ask_about_content takes `content_id: str` (not a list, no url/source_key)
    args = '{"content_id":"web::https://a.com/x","question":"why?"}'
    assert extract_content_id(args, None) == "web::https://a.com/x"


def test_extract_content_id_from_result_marker_fallback() -> None:
    result = "[content_id: tldr_data::https://hamel.dev/blog]\nPublished..."
    assert extract_content_id(None, result) == "tldr_data::https://hamel.dev/blog"


def test_extract_content_id_none_when_absent() -> None:
    assert extract_content_id('{"query":"hello"}', "no marker here") is None
