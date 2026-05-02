import pytest

from mcp_server._internal.uri import (
    build_article_uri,
    parse_article_uri,
    source_key_to_qualifier,
)


def test_source_key_to_qualifier_underscore_to_hyphen():
    assert source_key_to_qualifier("the_batch") == "the-batch"
    assert source_key_to_qualifier("medium") == "medium"
    assert source_key_to_qualifier("boring_cashcow") == "boring-cashcow"


def test_parse_article_uri_returns_source_key_and_id():
    source_key, content_id = parse_article_uri("article://medium/abc123")
    assert source_key == "medium"
    assert content_id == "abc123"


def test_parse_article_uri_hyphen_qualifier_to_underscore_source_key():
    source_key, _ = parse_article_uri("article://the-batch/issue-42")
    assert source_key == "the_batch"


def test_parse_article_uri_invalid_scheme_raises():
    with pytest.raises(ValueError):
        parse_article_uri("session://transcript/foo")


def test_build_article_uri_roundtrip():
    uri = build_article_uri("the_batch", "issue-42")
    assert uri == "article://the-batch/issue-42"
    sk, cid = parse_article_uri(uri)
    assert (sk, cid) == ("the_batch", "issue-42")
