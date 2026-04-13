# knowledge/fetcher/podcast.py
# Fetch podcast transcripts: download audio via httpx, transcribe via Groq Whisper.
#
# Named after the content type (not the service) because this module
# combines two services: httpx for audio download and Groq Whisper for
# speech-to-text. Neither name alone would be accurate.
#
# Sync functions to match the other fetcher modules.

import logging
import tempfile

from pathlib import Path
from urllib.parse import urlparse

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


def fetch(url: str) -> str:
    """Download podcast audio and transcribe via Groq Whisper.

    Handles chunking automatically for files >25 MB.
    Caller should wrap in try/except — raises ValueError if Groq API key missing.
    """
    if not settings.groq_api_key:
        raise ValueError("Groq API key not configured — cannot transcribe audio")

    audio_path = _download_audio(url)
    try:
        return _transcribe(audio_path)
    finally:
        audio_path.unlink(missing_ok=True)


def _download_audio(audio_url: str) -> Path:
    """Download podcast audio to a temp file."""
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
    logger.info("_download_audio: saved %d bytes to %s", len(resp.content), tmp.name)
    return Path(tmp.name)


def _transcribe(audio_path: Path) -> str:
    """Transcribe audio via Groq Whisper. Chunks automatically if >25 MB."""
    file_size = audio_path.stat().st_size
    logger.info("_transcribe: %s (%d bytes)", audio_path.name, file_size)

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
