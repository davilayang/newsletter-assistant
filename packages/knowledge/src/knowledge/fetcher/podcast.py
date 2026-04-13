# knowledge/fetcher/podcast.py
# Fetch podcast transcripts: download audio via httpx, transcribe via Groq Whisper.
#
# Named after the content type (not the service) because this module
# combines two services: httpx for audio download and Groq Whisper for
# speech-to-text. Neither name alone would be accurate.
#
# Sync functions to match the other fetcher modules.
# Uses ffmpeg directly for chunking to avoid loading entire files into memory
# (pydub loads raw PCM — a 75 MB MP3 becomes ~1.2 GB in RAM).

import logging
import shutil
import subprocess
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
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".ogg", ".wav", ".opus"}

_MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB — Groq free tier limit
_MAX_DOWNLOAD_SIZE = 500 * 1024 * 1024  # 500 MB — abort download beyond this
_CHUNK_SECONDS = 600  # 10 minutes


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

    Handles chunking automatically for files >25 MB using ffmpeg (no pydub).
    Streams the download to avoid holding the full response in memory.
    Raises ValueError if Groq API key missing.
    """
    audio_path = _download_audio(url)
    try:
        return transcribe_file(audio_path)
    finally:
        audio_path.unlink(missing_ok=True)


def _download_audio(audio_url: str) -> Path:
    """Stream-download podcast audio to a temp file."""
    parsed_suffix = Path(urlparse(audio_url).path).suffix.lower()
    suffix = parsed_suffix if parsed_suffix in AUDIO_EXTENSIONS else ".mp3"

    tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    tmp_path = Path(tmp.name)
    tmp.close()

    total = 0
    with httpx.Client(follow_redirects=True, timeout=300) as client:
        with client.stream("GET", audio_url) as resp:
            resp.raise_for_status()
            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                    f.write(chunk)
                    total += len(chunk)
                    if total > _MAX_DOWNLOAD_SIZE:
                        tmp_path.unlink(missing_ok=True)
                        raise ValueError(
                            f"Audio file exceeds {_MAX_DOWNLOAD_SIZE // (1024 * 1024)} MB limit"
                        )

    logger.info("_download_audio: streamed %d bytes to %s", total, tmp_path)
    return tmp_path


def transcribe_file(audio_path: Path) -> str:
    """Transcribe an audio file via Groq Whisper. Chunks via ffmpeg if >25 MB.

    Public so youtube_api can reuse after extracting audio with yt-dlp.
    Raises ValueError if Groq API key not configured.
    """
    if not settings.groq_api_key:
        raise ValueError("Groq API key not configured — cannot transcribe audio")

    file_size = audio_path.stat().st_size
    logger.info("transcribe_file: %s (%d bytes)", audio_path.name, file_size)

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


def _split_with_ffmpeg(audio_path: Path) -> list[Path]:
    """Split audio into chunks using ffmpeg subprocess.

    Produces 10-minute MP3 segments at 64kbps mono — well under the 25 MB limit.
    ffmpeg reads and writes in a streaming fashion, so memory stays low.
    """
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found — required for podcast chunking")

    chunk_dir = Path(tempfile.mkdtemp(prefix="podcast_chunks_"))
    pattern = str(chunk_dir / "chunk_%03d.mp3")

    cmd = [
        "ffmpeg",
        "-i",
        str(audio_path),
        "-f",
        "segment",
        "-segment_time",
        str(_CHUNK_SECONDS),
        "-ac",
        "1",  # mono
        "-ab",
        "64k",  # 64 kbps
        "-vn",  # drop any cover art
        "-y",  # overwrite
        pattern,
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        logger.error("ffmpeg split failed: %s", result.stderr[-500:])
        raise RuntimeError(f"ffmpeg split failed (exit {result.returncode})")

    chunk_paths = sorted(chunk_dir.glob("chunk_*.mp3"))
    logger.info("_split_with_ffmpeg: %d chunks in %s", len(chunk_paths), chunk_dir)
    return chunk_paths


def _transcribe_chunked(audio_path: Path) -> str:
    """Split audio with ffmpeg, transcribe each chunk, concatenate.

    Uses try/finally to ensure all temp chunk files are cleaned up on failure.
    """
    chunk_paths = _split_with_ffmpeg(audio_path)
    chunk_dir = chunk_paths[0].parent if chunk_paths else None

    transcripts: list[str] = []
    try:
        for i, path in enumerate(chunk_paths):
            logger.info(
                "_transcribe_chunked: transcribing chunk %d/%d (%d bytes)",
                i + 1,
                len(chunk_paths),
                path.stat().st_size,
            )
            text = _transcribe_single(path)
            transcripts.append(text)
    finally:
        if chunk_dir:
            shutil.rmtree(chunk_dir, ignore_errors=True)

    return "\n\n".join(transcripts)
