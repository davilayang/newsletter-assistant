import pytest

from mcp_server._internal.uri import decode_id_segment, piece_uri


@pytest.mark.parametrize(
    "content_id",
    ["medium::abc", "web::https://ex.com/a?v=1#t", "a b%c", "kp_queue::379d-6131"],
)
def test_piece_uri_id_is_one_segment_that_round_trips(content_id):
    uri = piece_uri("article", content_id)
    segment = uri.removeprefix("kos://piece/article/")
    assert "/" not in segment and "?" not in segment and "#" not in segment
    assert decode_id_segment(segment) == content_id


def test_piece_uri_keeps_colons_readable():
    assert piece_uri("article", "medium::abc") == "kos://piece/article/medium::abc"
