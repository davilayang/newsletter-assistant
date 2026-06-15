# knowledge/fetcher/youtube_api.py
# URL helpers for YouTube URLs. The transcript fetch itself runs in kp's
# standalone fetcher service after the Phase 4 cutover; this module is
# helpers-only. Kept (not deleted) because `orchestrator.source_key_for_url`
# and `orchestrator.normalize_url` need to classify YouTube URLs at dispatch
# time, before any HTTP call.

import re

from urllib.parse import parse_qs, urlparse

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
