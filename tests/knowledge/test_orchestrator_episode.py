# tests/knowledge/test_orchestrator_episode.py
# Unit tests for fetch_episode_and_cache — the podcast YouTube-first wrapper.
# All external calls (YouTube, Whisper, store, feed re-parse) are monkeypatched.

from unittest.mock import MagicMock, patch

from knowledge.fetcher.data_models import FetchResult
from knowledge.fetcher.orchestrator import fetch_episode_and_cache

_AUDIO_URL = "https://cdn.example.com/ep42.mp3"
_YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
_FEED_URL = "https://example.com/podcast.xml"
_TRANSCRIPT = "This is the transcript content." * 40  # >1000 chars


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _patch_tiers(youtube_result: FetchResult, podcast_result: FetchResult):
    """Inject controllable fetchers via knowledge.fetcher.orchestrator.get_fetch_tiers."""

    def _tiers(src_key: str):
        if src_key == "youtube":
            return [("youtube_captions", MagicMock(return_value=youtube_result))]
        return [("groq_whisper", MagicMock(return_value=podcast_result))]

    return patch("knowledge.fetcher.orchestrator.get_fetch_tiers", side_effect=_tiers)


def _patch_yt_lookup(yt_url: str | None):
    """Patch the feed re-parse helper so we don't actually fetch a feed."""
    return patch(
        "knowledge.fetcher.orchestrator._find_youtube_url_in_feed",
        return_value=yt_url,
    )


# ---------------------------------------------------------------------------
# YouTube-first: feed yields a YT URL and YT tier succeeds
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_youtube_first_success(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """When the feed yields a YT URL and YouTube succeeds, return its content
    without ever calling Whisper."""
    yt_result = FetchResult(content=_TRANSCRIPT, title="Ep 42", author="Alice")
    pod_result = FetchResult()  # never reached

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(_YOUTUBE_URL):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            title="Episode 42",
            author="Alice",
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    assert mock_upsert.call_count == 1
    kwargs = mock_upsert.call_args.kwargs
    assert kwargs["fetch_tier"] == "youtube_captions"
    assert kwargs["content_origin"] == "podcast"


# ---------------------------------------------------------------------------
# YT URL exists but YouTube tier returns empty → Whisper fallback
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_falls_back_to_whisper_when_youtube_empty(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """YT URL is present but its tier returns empty — Whisper runs second."""
    yt_result = FetchResult()
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(_YOUTUBE_URL):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    assert mock_upsert.call_count == 2
    tiers_used = [c.kwargs["fetch_tier"] for c in mock_upsert.call_args_list]
    assert "groq_whisper" in tiers_used


# ---------------------------------------------------------------------------
# Feed has no YT URL → straight to Whisper
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_no_youtube_in_feed_uses_whisper(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """Feed re-parse returns no YT URL → Whisper is the only tier tried."""
    yt_result = FetchResult(content="should not appear")
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(None):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    assert mock_upsert.call_count == 1
    kwargs = mock_upsert.call_args.kwargs
    assert kwargs["fetch_tier"] == "groq_whisper"


# ---------------------------------------------------------------------------
# No feed_url → straight to Whisper, no feed re-parse attempted
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_no_feed_url_skips_yt_lookup(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """Caller can opt out of YT-first by omitting feed_url."""
    pod_result = FetchResult(content=_TRANSCRIPT)

    with (
        _patch_tiers(FetchResult(), pod_result),
        patch(
            "knowledge.fetcher.orchestrator._find_youtube_url_in_feed"
        ) as mock_lookup,
    ):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=None,
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    mock_lookup.assert_not_called()
    assert mock_upsert.call_args.kwargs["fetch_tier"] == "groq_whisper"


# ---------------------------------------------------------------------------
# Single content_id (shared row across YT + Whisper attempts)
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_same_content_id_for_youtube_and_whisper(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """Both tier attempts must update the same content_id (audio-keyed)."""
    yt_result = FetchResult()  # fail → trigger Whisper
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(_YOUTUBE_URL):
        fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            source_key="test_podcast",
        )

    assert mock_upsert.call_count == 2
    ids = [c.kwargs["content_id"] for c in mock_upsert.call_args_list]
    assert ids[0] == ids[1]
    assert ids[0] == f"test_podcast::{_AUDIO_URL}"


# ---------------------------------------------------------------------------
# Stored source_key is the feed key, not the routing tier
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_row_keeps_feed_source_key(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """source_key on every row must be the subscription key, never the routing
    tier ('youtube' / 'podcast'). Datasette filters on source_key."""
    yt_result = FetchResult()  # fail → both tiers run
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(_YOUTUBE_URL):
        fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            source_key="test_podcast",
        )

    for call in mock_upsert.call_args_list:
        assert call.kwargs["source_key"] == "test_podcast"
