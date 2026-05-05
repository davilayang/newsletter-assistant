# tests/agent/test_tools_rss_dispatch.py
"""Tests for fetch_subscription_item dispatch in tools/subscriptions.py.

Covers:
- For each source type, fetch_and_cache is called with the right
  content_origin and the cfg's fetch_tiers.
- Cache hits skip the fetch entirely.

Patch-target notes:
  fetch_and_cache is imported inside the function body as
      "from knowledge.fetcher import fetch_and_cache".
  Patch path: "knowledge.fetcher.fetch_and_cache".
"""

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_AUDIO_URL = "https://audio.example.com/ep1.mp3"
_SOURCE_KEY = "test_podcast"
_FEED_URL = "https://example.com/feed.xml"
_CONTENT_ID = f"{_SOURCE_KEY}::{_AUDIO_URL}"

_EPISODE_DATE = date(2024, 1, 1)
_NEWSLETTER_ID = 99

_FETCH_AND_CACHE_PATCH = "knowledge.fetcher.fetch_and_cache"


def _make_cached_row(*, content_md: str = "") -> MagicMock:
    """Build a mock ContentRow stub for an episode."""
    row = MagicMock()
    row.content_md = content_md
    row.title = "Episode 1"
    row.author = "Test Host"
    row.content_date = _EPISODE_DATE
    row.newsletter_id = _NEWSLETTER_ID
    row.url = _AUDIO_URL
    return row


def _make_context() -> MagicMock:
    """Build a minimal mock RunContext.

    wait_if_not_interrupted actually awaits every task passed to it so that
    fetch_task.result() is valid when the production code calls it.
    """
    import asyncio

    async def _wait(tasks: list) -> None:
        for t in tasks:
            try:
                await asyncio.shield(t)
            except Exception:
                pass

    ctx = MagicMock()
    ctx.session = MagicMock()
    ctx.speech_handle = MagicMock()
    ctx.speech_handle.interrupted = False
    ctx.speech_handle.wait_if_not_interrupted = _wait
    return ctx


def _make_sub_agent_result(text: str):
    from agent.sub_agent import SubAgentResult

    return SubAgentResult(
        text=text,
        model="sub_agent/test",
        input_tokens=100,
        output_tokens=50,
        duration_ms=100.0,
    )


# ---------------------------------------------------------------------------
# Per-source-type content_origin tagging
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "src_type,type_attrs,fetch_tiers,expected_origin",
    [
        ("rss_podcast", {"feed_url": _FEED_URL}, ["groq_whisper"], "podcast"),
        (
            "youtube_playlist",
            {"playlist_id": "PLabc"},
            ["youtube_captions"],
            "youtube_playlist",
        ),
        ("email_listing", {"query": "from:medium"}, ["jina"], "newsletter"),
        ("email_content", {"query": "from:thebatch"}, ["jina"], "newsletter"),
    ],
)
@pytest.mark.asyncio
async def test_fetch_subscription_item_tags_content_origin_per_source_type(
    src_type: str,
    type_attrs: dict,
    fetch_tiers: list[str],
    expected_origin: str,
) -> None:
    """fetch_and_cache is called with content_origin derived from cfg['type']
    and tiers passed straight from cfg['fetch_tiers']."""
    cached = _make_cached_row()
    fetched = "Body content. " * 200

    with (
        patch(
            "agent.tools.subscriptions.store.make_content_id",
            return_value=_CONTENT_ID,
        ),
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=cached,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                _SOURCE_KEY: {
                    "type": src_type,
                    "type_attrs": type_attrs,
                    "fetch_tiers": fetch_tiers,
                }
            },
        ),
        patch(_FETCH_AND_CACHE_PATCH, return_value=fetched) as mock_fetch,
        patch(
            "agent.sub_agent.sub_agent_call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Key points."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(), url=_AUDIO_URL, source=_SOURCE_KEY
        )

    mock_fetch.assert_called_once()
    kwargs = mock_fetch.call_args.kwargs
    assert mock_fetch.call_args.args[0] == _AUDIO_URL
    assert kwargs["tiers"] == fetch_tiers
    assert kwargs["content_origin"] == expected_origin
    assert kwargs["source_key"] == _SOURCE_KEY
    assert result is not None


@pytest.mark.asyncio
async def test_cache_hit_skips_fetch_entirely() -> None:
    """A cache hit short-circuits fetch_and_cache."""
    cached = _make_cached_row(content_md="Cached article content. " * 10)

    with (
        patch(
            "agent.tools.subscriptions.store.make_content_id",
            return_value="medium::https://example.com/art",
        ),
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=cached,
        ),
        patch(_FETCH_AND_CACHE_PATCH) as mock_fetch,
        patch(
            "agent.sub_agent.sub_agent_call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Extracted."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        await fetch_subscription_item._func(
            _make_context(),
            url="https://example.com/art",
            source="medium",
        )

    mock_fetch.assert_not_called()
