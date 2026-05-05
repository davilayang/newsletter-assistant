# tests/agent/test_from_rss_episode.py
# Unit tests for fetch_episode_and_cache (in agent.subscriptions.from_rss).
# The wrapper is a thin pass-through to fetch_and_cache that tags the row
# with content_origin="podcast"; tests assert exactly that surface.

from unittest.mock import MagicMock, patch

from agent.subscriptions.from_rss import fetch_episode_and_cache
from knowledge.fetcher.data_models import FetchResult

_AUDIO_URL = "https://cdn.example.com/ep42.mp3"
_TRANSCRIPT = "This is the transcript content." * 40  # >1000 chars


def _patch_tier(name: str, result: FetchResult):
    """Replace one tier in the orchestrator's _TIER_FETCHERS."""
    return patch.dict(
        "knowledge.fetcher.orchestrator._TIER_FETCHERS",
        {name: MagicMock(return_value=result)},
    )


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_passes_tiers_through(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """fetch_tiers from YAML are forwarded to fetch_and_cache verbatim."""
    with _patch_tier("groq_whisper", FetchResult(content=_TRANSCRIPT)):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            fetch_tiers=["groq_whisper"],
            title="Episode 42",
            author="Alice",
            source_key="test_podcast",
        )

    assert result == _TRANSCRIPT
    kwargs = mock_upsert.call_args.kwargs
    assert kwargs["fetch_tier"] == "groq_whisper"
    assert kwargs["content_origin"] == "podcast"
    assert kwargs["source_key"] == "test_podcast"


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_returns_empty_string_on_tier_failure(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """When the tier returns no content, fetch_episode_and_cache returns ""."""
    with _patch_tier("groq_whisper", FetchResult()):
        result = fetch_episode_and_cache(
            _AUDIO_URL,
            fetch_tiers=["groq_whisper"],
            source_key="test_podcast",
        )

    assert result == ""
    assert mock_upsert.call_args.kwargs["scrape_status"] == "snippet_only"
    assert mock_upsert.call_args.kwargs["content_origin"] == "podcast"


@patch("knowledge.fetcher.orchestrator.store.upsert_content_result")
@patch("knowledge.fetcher.orchestrator.store.get_content_by_url", return_value=None)
@patch("knowledge.fetcher.orchestrator.store.get_content_by_id", return_value=None)
def test_episode_content_id_keyed_on_audio_url(
    mock_get_id: MagicMock,
    mock_get_url: MagicMock,
    mock_upsert: MagicMock,
) -> None:
    """The persisted content_id is derived from source_key + audio_url."""
    with _patch_tier("groq_whisper", FetchResult(content=_TRANSCRIPT)):
        fetch_episode_and_cache(
            _AUDIO_URL,
            fetch_tiers=["groq_whisper"],
            source_key="test_podcast",
        )

    assert mock_upsert.call_args.kwargs["content_id"] == f"test_podcast::{_AUDIO_URL}"
