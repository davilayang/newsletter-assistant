# knowledge/fetcher/youtube.py
# Fetch video transcripts from YouTube.
#
# Two tiers:
#   1. fetch_captions — pull existing captions via youtube-transcript-api (free, instant)
#   2. fetch_audio    — extract audio via yt-dlp, transcribe via Groq Whisper (fallback)
#
# Sync functions to match the other fetcher modules.

import logging
import re
import shutil
import subprocess
import tempfile

from pathlib import Path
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


# ---------------------------------------------------------------------------
# Tier 1: Captions (free, instant)
# ---------------------------------------------------------------------------


def fetch_captions(url: str) -> str:
    """Fetch transcript from YouTube captions. Prefers manual over auto-generated.

    Returns the full transcript as plain text, or empty string on failure.
    """
    from youtube_transcript_api import YouTubeTranscriptApi

    video_id = extract_video_id(url)
    if not video_id:
        logger.warning("fetch_captions: could not extract video ID from %s", url)
        return ""

    try:
        api = YouTubeTranscriptApi()
        transcript = api.fetch(video_id)
        text = " ".join(snippet.text for snippet in transcript.snippets)
        logger.info(
            "fetch_captions: got %d chars (lang=%s, generated=%s)",
            len(text),
            transcript.language_code,
            transcript.is_generated,
        )
        return text
    except Exception as exc:
        logger.warning("fetch_captions: failed for %s: %s", url, exc)
        return ""


# ---------------------------------------------------------------------------
# Tier 2: Audio extraction via yt-dlp + Groq Whisper (fallback)
# ---------------------------------------------------------------------------


def fetch_audio(url: str) -> str:
    """Extract audio from YouTube via yt-dlp, transcribe via Groq Whisper.

    Used as fallback when captions are unavailable.
    """
    from . import podcast

    audio_path = _extract_audio(url)
    try:
        return podcast.transcribe_file(audio_path)
    finally:
        shutil.rmtree(audio_path.parent, ignore_errors=True)


def _extract_audio(url: str) -> Path:
    """Extract audio from YouTube video via yt-dlp subprocess.

    Returns path to the extracted audio file. Caller must clean up
    the parent temp directory.
    """
    if not shutil.which("yt-dlp"):
        raise RuntimeError("yt-dlp not found — required for YouTube audio fallback")

    tmp_dir = Path(tempfile.mkdtemp(prefix="yt_audio_"))
    output_template = str(tmp_dir / "audio.%(ext)s")

    cmd = [
        "yt-dlp",
        "--extract-audio",
        "--audio-format",
        "mp3",
        "--audio-quality",
        "64K",
        "--no-playlist",
        "--no-warnings",
        "-o",
        output_template,
        url,
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError(f"yt-dlp failed: {result.stderr[-500:]}")

    audio_files = list(tmp_dir.glob("audio.*"))
    if not audio_files:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError("yt-dlp produced no output file")

    logger.info(
        "_extract_audio: %s (%d bytes)", audio_files[0], audio_files[0].stat().st_size
    )
    return audio_files[0]
