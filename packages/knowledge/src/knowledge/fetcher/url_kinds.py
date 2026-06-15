# knowledge/fetcher/url_kinds.py
# URL classifiers + ID extractors. Pure functions, no I/O — used by the
# orchestrator at dispatch time, before any HTTP call. After Phase 4 the
# fetch logic itself runs in kp's standalone fetcher service; NA only
# needs to recognise which kind a URL is so the orchestrator can choose
# between "dispatch to service" and "run NA-local tier" (podcast was the
# last NA-local fetch tier; it cut over with the rest of Phase 4 even
# though kp's podcast handler is still being deployed — failures during
# the deploy window surface as ServiceFetchFailed with the service's
# tier_log).

import re

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

# ---------------------------------------------------------------------------
# arXiv
# ---------------------------------------------------------------------------

_ARXIV_HOSTS = ("arxiv.org", "www.arxiv.org", "export.arxiv.org")

# New-style ID: 4 digits + '.' + 4-5 digits, optional version (vN).
# Old-style ID: archive/subject-class slug + '/' + 7 digits, optional version.
_NEW_ID_RE = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$")
_OLD_ID_RE = re.compile(r"^([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$")


def is_arxiv_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if host not in _ARXIV_HOSTS:
        return False
    path = parsed.path.strip("/")
    if not path:
        return False
    if path.startswith("abs/") or path.startswith("pdf/"):
        return _looks_like_arxiv_id(_strip_pdf_suffix(path.split("/", 1)[1]))
    return _looks_like_arxiv_id(_strip_pdf_suffix(path))


def _strip_pdf_suffix(s: str) -> str:
    return s[:-4] if s.endswith(".pdf") else s


def _looks_like_arxiv_id(candidate: str) -> bool:
    return bool(_NEW_ID_RE.match(candidate) or _OLD_ID_RE.match(candidate))


def extract_arxiv_id(url: str) -> str:
    """Extract canonical (version-stripped) arXiv ID; raises ValueError on miss."""
    parsed = urlparse(url)
    path = parsed.path.strip("/")
    if path.startswith(("abs/", "pdf/")):
        path = path.split("/", 1)[1]
    path = _strip_pdf_suffix(path)

    m = _NEW_ID_RE.match(path) or _OLD_ID_RE.match(path)
    if not m:
        raise ValueError(f"not a recognisable arXiv ID in URL: {url!r}")
    return m.group(1)


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------

_YOUTUBE_DOMAINS = {"youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_YOUTUBE_VIDEO_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")


def is_youtube_url(url: str) -> bool:
    try:
        hostname = urlparse(url).hostname or ""
    except Exception:
        return False
    hostname = hostname.removeprefix("www.")
    return hostname in _YOUTUBE_DOMAINS and extract_video_id(url) is not None


def extract_video_id(url: str) -> str | None:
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
# Facebook
# ---------------------------------------------------------------------------

# Bare hosts allowed; any *.facebook.com subdomain also matches via suffix.
# Suffix match anchors on `.facebook.com` so spoofs like `facebook.example.com`
# stay rejected.
_FB_BARE_HOSTS = frozenset({"facebook.com", "fb.com", "fb.watch"})


def is_facebook_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").removeprefix("www.")
    except Exception:
        return False
    if host in _FB_BARE_HOSTS:
        return True
    return host.endswith(".facebook.com")


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def is_pdf_url(url: str) -> bool:
    try:
        path = (urlparse(url).path or "").lower()
    except Exception:
        return False
    return path.endswith(".pdf")


# ---------------------------------------------------------------------------
# Audio (podcast)
# ---------------------------------------------------------------------------

_AUDIO_CONTENT_TYPES = {
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/x-m4a",
    "audio/ogg",
    "audio/wav",
}
_AUDIO_EXTENSIONS = {".mp3", ".m4a", ".ogg", ".wav", ".opus"}


def is_audio_url(url: str) -> bool:
    """Audio URL test by extension; falls back to HEAD content-type.

    HEAD may 405/timeout — gracefully returns False.
    """
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in _AUDIO_EXTENSIONS:
        return True

    try:
        with httpx.Client(follow_redirects=True, timeout=10) as client:
            resp = client.head(url)
            content_type = resp.headers.get("content-type", "").split(";")[0].strip()
            return content_type in _AUDIO_CONTENT_TYPES
    except (httpx.HTTPError, httpx.TimeoutException):
        return False
