# tests/knowledge/test_extract_client.py
# The source-kind mapping NA sends to kp's `POST /v1/extract`.
#
# kp does not validate `content_type` — the value goes into the article
# envelope and its prompts branch on it, so an unmapped source does not error,
# it just makes every prompt read the content as prose. A transcript read as
# prose is the failure this mapping exists to prevent, and it is silent, so it
# is asserted here rather than trusted.

import httpx
import pytest

from knowledge.fetcher.extract_client import (
    ExtractionUnavailable,
    content_type_for_source,
    extract_via_service,
)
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


# --- The raise-only-ExtractionUnavailable contract -------------------------
#
# `extract_content` (services/agent/src/agent/tools/_common.py) catches exactly
# one exception type and falls back to speaking the raw article. Anything else
# escaping this function aborts the voice turn instead, losing content already
# fetched and paid for. So every way a reply can be unusable has to arrive as
# `ExtractionUnavailable`, including the ones that come back with a 200.


def _client_returning(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://kp-fetcher"
    )


@pytest.mark.asyncio
async def test_a_200_missing_a_results_field_raises_extraction_unavailable() -> None:
    """kp renaming `payload` inside `results[]` must degrade to raw content.

    The wire shape is a cross-repo contract this repo reads untyped, so a rename
    on kp's side lands here as a missing key at runtime with nothing to catch it.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [{"task": "narrative"}]})

    async with _client_returning(handler) as client:
        with pytest.raises(ExtractionUnavailable):
            await extract_via_service(
                client, content="body", content_type="article", tasks=["narrative"]
            )


@pytest.mark.asyncio
async def test_a_non_200_whose_body_is_not_an_object_raises_extraction_unavailable() -> (
    None
):
    """The error route must not have its own error.

    kp always replies with a problem+json object, but NA reaches it through a
    Docker network and, in deployment, a reverse proxy — and a gateway rejecting
    the request can answer with a bare JSON string. `problem.get` has no meaning
    on one.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(504, json="upstream timeout")

    async with _client_returning(handler) as client:
        with pytest.raises(ExtractionUnavailable):
            await extract_via_service(
                client, content="body", content_type="article", tasks=["narrative"]
            )


@pytest.mark.asyncio
async def test_a_well_formed_reply_is_indexed_by_task() -> None:
    """The guard above catches broadly, so the shape it must NOT catch is pinned
    here: a partial batch — one task's payload plus another's named failure —
    which is the normal case a voice turn is built to survive."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [{"task": "narrative", "payload": {"core_idea": "x"}}],
                "errors": [
                    {
                        "task": "topic_card",
                        "code": "TASK_FAILED",
                        "detail": "schema refusal",
                    }
                ],
                "calls": [{"task": "narrative", "model": "gpt-5"}],
                "cache_hits": ["narrative"],
            },
        )

    async with _client_returning(handler) as client:
        result = await extract_via_service(
            client,
            content="body",
            content_type="article",
            tasks=["narrative", "topic_card"],
        )

    assert result.payloads == {"narrative": {"core_idea": "x"}}
    assert result.failures == {"topic_card": "TASK_FAILED: schema refusal"}
    assert result.calls == [{"task": "narrative", "model": "gpt-5"}]
    assert result.cache_hits == ["narrative"]


@pytest.mark.asyncio
async def test_a_200_whose_calls_is_not_a_list_raises_rather_than_flowing_on() -> None:
    """A wrong type that parses cleanly is the dangerous shape.

    `payload.get("calls") or []` accepts a scalar, so `ExtractResult.calls`
    escapes as `1` and the failure surfaces a layer later — `for call in 1` in
    the telemetry writer, past every fallback, killing a turn whose narrative
    arrived intact. The same holds for `cache_hits`, which is later joined into
    a log line. Both are rejected at the boundary that knows the wire shape.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [{"task": "narrative", "payload": {"core_idea": "x"}}],
                "calls": 1,
            },
        )

    def cache_hits_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [{"task": "narrative", "payload": {"core_idea": "x"}}],
                "cache_hits": [1],
            },
        )

    for h in (handler, cache_hits_handler):
        async with _client_returning(h) as client:
            with pytest.raises(ExtractionUnavailable):
                await extract_via_service(
                    client, content="body", content_type="article", tasks=["narrative"]
                )
