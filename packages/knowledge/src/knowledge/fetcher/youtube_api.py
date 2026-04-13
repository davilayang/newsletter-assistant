# knowledge/fetcher/youtube_api.py
# Fetch video transcripts from YouTube via youtube-transcript-api.
#
# Sync functions to match the other fetcher modules.

import logging
import re

from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

# After removeprefix("www."), hostnames are checked against this set.
_YOUTUBE_DOMAINS = {"youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_YOUTUBE_VIDEO_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")


def is_youtube_url(url: str) -> bool:
    """Check if URL is a YouTube video link."""
    try:
        hostname = urlparse(url).hostname or ""
    except Exception:
        return False
    hostname = hostname.removeprefix("www.")
    return hostname in _YOUTUBE_DOMAINS and extract_video_id(url) is not None


def extract_video_id(url: str) -> str | None:
    """Extract the 11-char video ID from a YouTube URL."""
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").removeprefix("www.")

    if hostname == "youtu.be":
        video_id = parsed.path.lstrip("/").split("/")[0]
    elif hostname in _YOUTUBE_DOMAINS:
        if parsed.path.startswith(("/embed/", "/v/", "/shorts/")):
            video_id = parsed.path.split("/")[2]
        else:
            video_id = parse_qs(parsed.query).get("v", [""])[0]
    else:
        return None

    return video_id if _YOUTUBE_VIDEO_RE.match(video_id) else None


def _build_api():  # -> YouTubeTranscriptApi
    """Build API client, with optional SOCKS proxy for cloud deployments."""
    from core.config import settings
    from youtube_transcript_api import YouTubeTranscriptApi

    if settings.youtube_proxy_url:
        from youtube_transcript_api.proxies import GenericProxyConfig

        proxy = GenericProxyConfig(https_url=settings.youtube_proxy_url)
        logger.info("Using YouTube proxy: %s", settings.youtube_proxy_url)
        return YouTubeTranscriptApi(proxy_config=proxy)

    return YouTubeTranscriptApi()


def fetch(url: str) -> str:
    """Fetch transcript from a YouTube video. Prefers manual over auto-generated.

    Routes through YOUTUBE_PROXY_URL if configured (for cloud deployments
    where YouTube blocks the server IP).

    Returns the full transcript as plain text, or empty string on failure.
    """
    video_id = extract_video_id(url)
    if not video_id:
        logger.warning("fetch: could not extract video ID from %s", url)
        return ""

    try:
        api = _build_api()
        transcript = api.fetch(video_id)
        text = " ".join(snippet.text for snippet in transcript.snippets)
        logger.info(
            "fetch: got %d chars (lang=%s, generated=%s)",
            len(text),
            transcript.language_code,
            transcript.is_generated,
        )
        return text
    except Exception as exc:
        logger.warning("fetch: failed for %s: %s", url, exc)
        return ""
