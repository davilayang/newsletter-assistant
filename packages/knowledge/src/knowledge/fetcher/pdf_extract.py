# knowledge/fetcher/pdf_extract.py
# PDF → markdown extraction via pymupdf4llm. Local, fast, no API hop.
#
# Voice agent prefers latency over polish here — heavier extractions
# (multi-page papers with tables / figures) go through kp's async
# Dagster pipeline, surfaced back to NA via the `kp_queue_cache` tier.

import logging
import tempfile

import httpx
import pymupdf4llm

from .data_models import FetchResult  # noqa: F401  (kept for type-symmetry)

logger = logging.getLogger(__name__)

# httpx timeout for the PDF byte download. 60s covers slow CDNs while
# failing fast on dead hosts.
_REQUEST_TIMEOUT_S = 60.0


def extract_pdf_markdown(url: str) -> str:
    """Download a PDF and render it to markdown via pymupdf4llm.

    Raises ``ValueError`` on download or render failure so the tier
    wrapper can convert to ``FetchResult(error=...)``.
    """
    try:
        resp = httpx.get(url, follow_redirects=True, timeout=_REQUEST_TIMEOUT_S)
    except httpx.HTTPError as exc:
        raise ValueError(f"pdf download failed: {exc}") from exc

    if resp.status_code >= 400:
        raise ValueError(f"pdf download HTTP {resp.status_code}")

    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
            tmp.write(resp.content)
            tmp.flush()
            md = pymupdf4llm.to_markdown(tmp.name)
    except Exception as exc:
        raise ValueError(f"pymupdf4llm render failed: {exc}") from exc

    if not md:
        raise ValueError("pymupdf4llm produced empty markdown")

    logger.info(
        "pdf_extract: pymupdf4llm rendered %s (%d chars)",
        url,
        len(md),
    )
    return md
