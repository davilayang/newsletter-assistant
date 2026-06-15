# knowledge/fetcher/arxiv_fetcher.py
# URL helpers for arXiv URLs. The fetch path itself runs in kp's standalone
# fetcher service — this module is helpers-only after the Phase 4 cutover.
# Kept here (not deleted) because `orchestrator.source_key_for_url` and
# `orchestrator.normalize_url` call `is_arxiv_url` + `extract_arxiv_id` at
# dispatch time, before any HTTP call.

import re

from urllib.parse import urlparse

_ARXIV_HOSTS = ("arxiv.org", "www.arxiv.org", "export.arxiv.org")

# New-style ID: 4 digits + '.' + 4-5 digits, optional version (vN).
# Old-style ID: archive/subject-class slug + '/' + 7 digits, optional version.
_NEW_ID_RE = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$")
_OLD_ID_RE = re.compile(r"^([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$")


def is_arxiv_url(url: str) -> bool:
    """Return True if ``url`` points at an arXiv abstract or PDF page."""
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
        return _looks_like_id(_strip_pdf_suffix(path.split("/", 1)[1]))
    return _looks_like_id(_strip_pdf_suffix(path))


def _strip_pdf_suffix(s: str) -> str:
    return s[:-4] if s.endswith(".pdf") else s


def _looks_like_id(candidate: str) -> bool:
    return bool(_NEW_ID_RE.match(candidate) or _OLD_ID_RE.match(candidate))


def extract_arxiv_id(url: str) -> str:
    """Extract the canonical (version-stripped) arXiv ID from a URL.

    `orchestrator.normalize_url` calls this to canonicalise arXiv URLs so a
    paper's abs page and PDF share one cache key. Raises ``ValueError`` if
    the URL has no recognisable ID.
    """
    parsed = urlparse(url)
    path = parsed.path.strip("/")
    if path.startswith(("abs/", "pdf/")):
        path = path.split("/", 1)[1]
    path = _strip_pdf_suffix(path)

    m = _NEW_ID_RE.match(path) or _OLD_ID_RE.match(path)
    if not m:
        raise ValueError(f"not a recognisable arXiv ID in URL: {url!r}")
    return m.group(1)
