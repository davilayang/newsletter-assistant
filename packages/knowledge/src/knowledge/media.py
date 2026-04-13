# knowledge/media.py
# Audio transcription (podcast) and video transcript extraction (YouTube).
#
# All functions are sync to match the existing fetcher modules
# (jina.py, rapid_api.py, tavily.py) — fetch_and_cache runs in a
# thread executor and cannot await.

import logging
import re
import tempfile

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from core.config import settings
from groq import Groq

logger = logging.getLogger(__name__)

AUDIO_CONTENT_TYPES = {
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/x-m4a",
    "audio/ogg",
    "audio/wav",
}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".mp4", ".ogg", ".wav", ".opus"}

_MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB — Groq free tier limit

# After removeprefix("www."), hostnames are checked against this set.
_YOUTUBE_DOMAINS = {"youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_YOUTUBE_VIDEO_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")


# ---------------------------------------------------------------------------
# YouTube transcript extraction
# ---------------------------------------------------------------------------


def is_youtube_url(url: str) -> bool:
    """Check if URL is a YouTube video link."""
    try:
        hostname = urlparse(url).hostname or ""
    except Exception:
        return False
    hostname = hostname.removeprefix("www.")
    return hostname in _YOUTUBE_DOMAINS and extract_youtube_video_id(url) is not None


def extract_youtube_video_id(url: str) -> str | None:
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


def fetch_youtube_transcript(url: str) -> str:
    """Fetch transcript from a YouTube video. Prefers manual over auto-generated.

    Returns the full transcript as plain text, or empty string on failure.
    """
    from youtube_transcript_api import YouTubeTranscriptApi

    video_id = extract_youtube_video_id(url)
    if not video_id:
        logger.warning(
            "fetch_youtube_transcript: could not extract video ID from %s", url
        )
        return ""

    try:
        api = YouTubeTranscriptApi()
        transcript = api.fetch(video_id)
        text = " ".join(snippet.text for snippet in transcript.snippets)
        logger.info(
            "fetch_youtube_transcript: got %d chars (lang=%s, generated=%s)",
            len(text),
            transcript.language_code,
            transcript.is_generated,
        )
        return text
    except Exception as exc:
        logger.warning("fetch_youtube_transcript: failed for %s: %s", url, exc)
        return ""


# ---------------------------------------------------------------------------
# Audio detection and transcription
# ---------------------------------------------------------------------------


def is_audio_url(url: str) -> bool:
    """Check if URL points to audio content (by extension or HEAD request).

    HEAD request may fail (405, timeout, octet-stream) — gracefully returns False.
    """
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in AUDIO_EXTENSIONS:
        return True

    try:
        with httpx.Client(follow_redirects=True, timeout=10) as client:
            resp = client.head(url)
            content_type = resp.headers.get("content-type", "").split(";")[0].strip()
            return content_type in AUDIO_CONTENT_TYPES
    except (httpx.HTTPError, httpx.TimeoutException):
        return False


def download_audio(audio_url: str) -> Path:
    """Download podcast audio to a temp file. Caller must clean up."""
    with httpx.Client(follow_redirects=True, timeout=300) as client:
        resp = client.get(audio_url)
        resp.raise_for_status()

    suffix = ".mp3"
    for ext in AUDIO_EXTENSIONS:
        if ext in audio_url.lower():
            suffix = ext
            break

    tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    Path(tmp.name).write_bytes(resp.content)
    logger.info("download_audio: saved %d bytes to %s", len(resp.content), tmp.name)
    return Path(tmp.name)


def transcribe(audio_path: Path) -> str:
    """Transcribe audio via Groq Whisper. Chunks automatically if >25 MB.

    Raises:
        ValueError: If groq_api_key is not configured.
    """
    if not settings.groq_api_key:
        raise ValueError("Groq API key not configured — cannot transcribe audio")

    file_size = audio_path.stat().st_size
    logger.info("transcribe: %s (%d bytes)", audio_path.name, file_size)

    if file_size <= _MAX_FILE_SIZE:
        return _transcribe_single(audio_path)

    return _transcribe_chunked(audio_path)


def _transcribe_single(audio_path: Path) -> str:
    """Single-file transcription via Groq Whisper API."""
    client = Groq(api_key=settings.groq_api_key)
    with open(audio_path, "rb") as f:
        response = client.audio.transcriptions.create(
            model="whisper-large-v3-turbo",
            file=f,
            response_format="verbose_json",
        )
    logger.info("_transcribe_single: got %d chars", len(response.text))
    return response.text


def _transcribe_chunked(audio_path: Path, chunk_minutes: int = 10) -> str:
    """Split audio into chunks, transcribe each, concatenate.

    Uses try/finally to ensure all temp chunk files are cleaned up on failure.
    Requires ffmpeg (system dependency for pydub).
    """
    from pydub import AudioSegment

    logger.info("_transcribe_chunked: splitting into %d-min chunks", chunk_minutes)
    audio = AudioSegment.from_file(str(audio_path))
    chunk_ms = chunk_minutes * 60 * 1000
    chunks = [audio[i : i + chunk_ms] for i in range(0, len(audio), chunk_ms)]
    logger.info("_transcribe_chunked: %d chunks from %d ms", len(chunks), len(audio))

    chunk_paths: list[Path] = []
    for chunk in chunks:
        tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
        chunk.export(tmp.name, format="mp3", bitrate="64k")
        chunk_paths.append(Path(tmp.name))

    transcripts: list[str] = []
    try:
        for i, path in enumerate(chunk_paths):
            logger.info(
                "_transcribe_chunked: transcribing chunk %d/%d", i + 1, len(chunk_paths)
            )
            text = _transcribe_single(path)
            transcripts.append(text)
    finally:
        for path in chunk_paths:
            path.unlink(missing_ok=True)

    return "\n\n".join(transcripts)
