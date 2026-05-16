# knowledge/fetcher/pdf_fetcher.py
# Generic-PDF tier — thin shim around `extract_pdf_markdown`. The provider
# chain (LlamaParse REST → pymupdf4llm) lives in `pdf_extract.py`; this module
# only wraps the call in a FetchResult for the orchestrator.

import logging

from core.config import settings

from .data_models import FetchResult
from .pdf_extract import extract_pdf_markdown

logger = logging.getLogger(__name__)


def fetch(url: str) -> FetchResult:
    """Fetch a generic PDF URL as markdown via the shared extractor.

    Tier function — matches ``Callable[[str], FetchResult]``. Catches all
    exceptions and returns ``FetchResult(error=...)`` so the orchestrator can
    move on.
    """
    try:
        md, provider = extract_pdf_markdown(url, tier=settings.llama_parse_tier_pdf)
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"[:300]
        logger.warning("pdf tier: %s for %s", reason, url)
        return FetchResult(error=reason)

    logger.info("pdf tier: extracted via %s for %s", provider, url)
    return FetchResult(content=md)
