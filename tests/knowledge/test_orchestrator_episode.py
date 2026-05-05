# tests/knowledge/test_orchestrator_episode.py
# Unit tests for fetch_episode_and_cache — the podcast YouTube-first wrapper.
# All external calls (YouTube, Whisper, store) are monkeypatched.

from unittest.mock import MagicMock, patch

from knowledge.fetcher.data_models import FetchResult
from knowledge.fetcher.orchestrator import fetch_episode_and_cache

_AUDIO_URL = "https://cdn.example.com/ep42.mp3"
_YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
_TRANSCRIPT = "This is the transcript content." * 40  # >1000 chars


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _patch_tiers(youtube_result: FetchResult, podcast_result: FetchResult):
    """Return a patch for get_fetch_tiers that injects controllable fetchers."""

    def _tiers(src_key: str):
        if src_key == "youtube":
            return [("youtube_captions", MagicMock(return_value=youtube_result))]
        return [("groq_whisper", MagicMock(return_value=podcast_result))]

    return patch("knowledge.fetcher.orchestrator.get_fetch_tiers", side_effect=_tiers)


# ---------------------------------------------------------------------------
# YouTube-first: YouTube succeeds
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_youtube_first_success(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """When YouTube succeeds, return its content without calling Whisper."""
    yt_result = FetchResult(content=_TRANSCRIPT, title="Ep 42", author="Alice")
    pod_result = FetchResult()  # empty — should never be reached

    with _patch_tiers(yt_result, pod_result):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=_YOUTUBE_URL,
            title="Episode 42",
            author="Alice",
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    # Only one upsert call (YouTube succeeded, no Whisper fallback)
    assert mock_upsert.call_count == 1
    kwargs = mock_upsert.call_args.kwargs
    assert kwargs["fetch_tier"] == "youtube_captions"
    assert kwargs["content_origin"] == "podcast"


# ---------------------------------------------------------------------------
# YouTube-first: YouTube empty → Whisper fallback
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_falls_back_to_whisper_when_youtube_empty(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """When YouTube returns empty, Whisper must be tried and its result returned."""
    yt_result = FetchResult()  # empty
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=_YOUTUBE_URL,
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    # Two upsert calls: one for YouTube (failed), one for Whisper (success)
    assert mock_upsert.call_count == 2
    tiers_used = [c.kwargs["fetch_tier"] for c in mock_upsert.call_args_list]
    assert "groq_whisper" in tiers_used


# ---------------------------------------------------------------------------
# No YouTube URL — goes straight to Whisper
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_no_youtube_url_uses_whisper(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """When no youtube_url is given, Whisper is the only tier tried."""
    yt_result = FetchResult(content="should not appear")
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=None,
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    assert mock_upsert.call_count == 1
    kwargs = mock_upsert.call_args.kwargs
    assert kwargs["fetch_tier"] == "groq_whisper"


# ---------------------------------------------------------------------------
# Single content_id (shared row)
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_same_content_id_for_youtube_and_whisper(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """Both YouTube and Whisper upsert calls must use the same content_id."""
    yt_result = FetchResult()  # fail → trigger Whisper
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result):
        fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=_YOUTUBE_URL,
            source_key="test_podcast",
        )

    assert mock_upsert.call_count == 2
    ids = [c.kwargs["content_id"] for c in mock_upsert.call_args_list]
    # Both calls must share the same content_id
    assert ids[0] == ids[1]
    # content_id is derived from source_key + audio_url
    assert ids[0] == f"test_podcast::{_AUDIO_URL}"


# ---------------------------------------------------------------------------
# secondary_url populated correctly
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_secondary_url_is_audio_when_youtube_succeeds(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """When YouTube succeeds, secondary_url must be the audio_url."""
    yt_result = FetchResult(content=_TRANSCRIPT)
    pod_result = FetchResult()

    with _patch_tiers(yt_result, pod_result):
        fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=_YOUTUBE_URL,
            source_key="test_podcast",
        )

    kwargs = mock_upsert.call_args.kwargs
    assert kwargs["secondary_url"] == _AUDIO_URL


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_secondary_url_is_youtube_when_whisper_used(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """When Whisper is used, secondary_url must be the youtube_url (or None)."""
    yt_result = FetchResult()  # fail → Whisper
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result):
        fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=_YOUTUBE_URL,
            source_key="test_podcast",
        )

    # Last upsert is Whisper — secondary_url should be the YouTube URL
    whisper_kwargs = mock_upsert.call_args_list[-1].kwargs
    assert whisper_kwargs["secondary_url"] == _YOUTUBE_URL


# ---------------------------------------------------------------------------
# fetch_tier set correctly
# ---------------------------------------------------------------------------


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_fetch_tier_youtube_captions_on_youtube_success(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    yt_result = FetchResult(content=_TRANSCRIPT)
    pod_result = FetchResult()

    with _patch_tiers(yt_result, pod_result):
        fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=_YOUTUBE_URL,
            source_key="test_podcast",
        )

    kwargs = mock_upsert.call_args.kwargs
    assert kwargs["fetch_tier"] == "youtube_captions"


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_fetch_tier_groq_whisper_on_fallback(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    yt_result = FetchResult()  # fail
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result):
        fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=_YOUTUBE_URL,
            source_key="test_podcast",
        )

    whisper_kwargs = mock_upsert.call_args_list[-1].kwargs
    assert whisper_kwargs["fetch_tier"] == "groq_whisper"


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
    """The stored source_key must be the feed name (e.g. 'test_podcast'),
    not the routing tier ('youtube' / 'podcast'). Otherwise Datasette filters
    by feed name miss the row."""
    yt_result = FetchResult()  # fail → both tiers run
    pod_result = FetchResult(content=_TRANSCRIPT)

    with _patch_tiers(yt_result, pod_result):
        fetch_episode_and_cache(
            _AUDIO_URL,
            youtube_url=_YOUTUBE_URL,
            source_key="test_podcast",
        )

    for call in mock_upsert.call_args_list:
        assert call.kwargs["source_key"] == "test_podcast"
