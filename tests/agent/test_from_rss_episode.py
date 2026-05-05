# tests/agent/test_from_rss_episode.py
# Unit tests for fetch_episode_and_cache (in agent.subscriptions.from_rss).
# All external calls (YouTube tier, Whisper tier, store, feed re-parse) are
# monkeypatched.

from unittest.mock import MagicMock, patch

from agent.subscriptions.from_rss import fetch_episode_and_cache
from knowledge.fetcher.data_models import FetchResult

_AUDIO_URL = "https://cdn.example.com/ep42.mp3"
_YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
_FEED_URL = "https://example.com/podcast.xml"
_TRANSCRIPT = "This is the transcript content." * 40  # >1000 chars

# Default tier list for episode tests — mirrors how Lex-Fridman-style
# subscriptions configure their fetch_tiers.
_TIERS_YT_FIRST = ["youtube_captions", "groq_whisper"]
_TIERS_WHISPER_ONLY = ["groq_whisper"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _patch_tiers(youtube_result: FetchResult, podcast_result: FetchResult):
    """Replace the orchestrator's _TIER_FETCHERS entries for YT + Whisper."""
    return patch.dict(
        "knowledge.fetcher.orchestrator._TIER_FETCHERS",
        {
            "youtube_captions": MagicMock(return_value=youtube_result),
            "groq_whisper": MagicMock(return_value=podcast_result),
        },
    )


def _patch_yt_lookup(yt_url: str | None):
    """Patch the feed re-parse helper so we don't actually fetch a feed."""
    return patch(
        "agent.subscriptions.from_rss._find_youtube_url_in_feed",
        return_value=yt_url,
    )


# ---------------------------------------------------------------------------
# YT-first: feed yields a YT URL and YT tier succeeds
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_youtube_first_success(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """fetch_tiers=[youtube_captions, groq_whisper] + feed has YT URL +
    YT tier returns content → returns content without ever calling Whisper."""
    yt_result = FetchResult(content=_TRANSCRIPT, title="Ep 42", author="Alice")
    pod_result = FetchResult()

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(_YOUTUBE_URL):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            fetch_tiers=_TIERS_YT_FIRST,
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
# YT URL exists but YT tier returns empty → Whisper fallback
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_falls_back_to_whisper_when_youtube_empty(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    yt_result = FetchResult()
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(_YOUTUBE_URL):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            fetch_tiers=_TIERS_YT_FIRST,
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    assert mock_upsert.call_count == 2
    tiers_used = [c.kwargs["fetch_tier"] for c in mock_upsert.call_args_list]
    assert "groq_whisper" in tiers_used


# ---------------------------------------------------------------------------
# Feed has no YT URL → YT tier is skipped, Whisper runs
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_no_youtube_in_feed_uses_whisper(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """Feed re-parse yields no YT URL → YT tier skipped, only Whisper runs."""
    yt_result = FetchResult(content="should not appear")
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(None):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            fetch_tiers=_TIERS_YT_FIRST,
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    assert mock_upsert.call_count == 1
    kwargs = mock_upsert.call_args.kwargs
    assert kwargs["fetch_tier"] == "groq_whisper"


# ---------------------------------------------------------------------------
# fetch_tiers omitting youtube_captions never re-parses the feed
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_whisper_only_tiers_skip_yt_lookup(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """A subscription with fetch_tiers=[groq_whisper] (the per-type default)
    never triggers the feed re-parse — that work is YT-tier-specific."""
    pod_result = FetchResult(content=_TRANSCRIPT)

    with (
        _patch_tiers(FetchResult(), pod_result),
        patch("agent.subscriptions.from_rss._find_youtube_url_in_feed") as mock_lookup,
    ):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            fetch_tiers=_TIERS_WHISPER_ONLY,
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
    yt_result = FetchResult()  # fail → trigger Whisper
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(_YOUTUBE_URL):
        fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            fetch_tiers=_TIERS_YT_FIRST,
            source_key="test_podcast",
        )

    assert mock_upsert.call_count == 2
    ids = [c.kwargs["content_id"] for c in mock_upsert.call_args_list]
    assert ids[0] == ids[1]
    assert ids[0] == f"test_podcast::{_AUDIO_URL}"


# ---------------------------------------------------------------------------
# Stored source_key is the feed key, not a routing tier name
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_row_keeps_feed_source_key(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    yt_result = FetchResult()  # fail → both tiers run
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result), _patch_yt_lookup(_YOUTUBE_URL):
        fetch_episode_and_cache(
            _AUDIO_URL,
            feed_url=_FEED_URL,
            fetch_tiers=_TIERS_YT_FIRST,
            source_key="test_podcast",
        )

    for call in mock_upsert.call_args_list:
        assert call.kwargs["source_key"] == "test_podcast"
