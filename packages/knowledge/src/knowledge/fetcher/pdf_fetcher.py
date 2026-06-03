# knowledge/fetcher/pdf_fetcher.py
# Generic-PDF tier — thin shim around `extract_pdf_markdown` (pymupdf4llm).
# Heavier PDFs (multi-page papers, tables) should land in kp's queue and
# surface back via kp_queue_cache; this tier is the live-turn fallback.

import logging

from .data_models import FetchResult
from .pdf_extract import extract_pdf_markdown

logger = logging.getLogger(__name__)


def fetch(url: str) -> FetchResult:
    """Fetch a generic PDF URL as markdown via pymupdf4llm.

    Matches the standard ``Callable[[str], FetchResult]`` tier contract —
    catches the extractor's ``ValueError`` (download or render failure)
    and surfaces it as ``FetchResult(error=...)``.
    """
    try:
        md = extract_pdf_markdown(url)
    except ValueError as exc:
        logger.warning("pdf tier: %s for %s", exc, url)
        return FetchResult(error=str(exc))
    return FetchResult(content=md)
