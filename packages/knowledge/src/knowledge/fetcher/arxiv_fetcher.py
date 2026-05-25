# knowledge/fetcher/arxiv_fetcher.py
# arXiv tier — metadata via the `arxiv` PyPI client, PDF → markdown via the
# shared extractor (LlamaParse REST → pymupdf4llm fallback).
#
# Module named `arxiv_fetcher` (not `arxiv`) to avoid shadowing the PyPI package.

import logging
import re
import threading
import time

from urllib.parse import urlparse

import arxiv

from core.config import settings
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_delay,
    wait_exponential_jitter,
)

from .data_models import FetchResult
from .pdf_extract import extract_pdf_markdown

logger = logging.getLogger(__name__)

# Serialise arxiv calls process-wide so concurrent voice turns don't amplify
# each other into worse 429 rate-limiting.
_ARXIV_SEMAPHORE = threading.Semaphore(1)

# Tenacity retry budget for the arxiv metadata call. The inner arxiv.Client
# is set to num_retries=1 (single attempt per outer try) so this is the
# single retry layer — no double-retry. 15s is the voice-UX wall: beyond
# that, fail and let the user re-ask.
_RETRY_STOP_AFTER_SECONDS = 15
_RETRY_WAIT_INITIAL = 2
_RETRY_WAIT_MAX = 8

_ARXIV_HOSTS = ("arxiv.org", "www.arxiv.org", "export.arxiv.org")

# New-style ID: 4 digits + '.' + 4-5 digits, optional version (vN).
# Old-style ID: archive/subject-class slug + '/' + 7 digits, optional version.
_NEW_ID_RE = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$")
_OLD_ID_RE = re.compile(r"^([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$")


class _NoArxivRecord(Exception):
    """Sentinel — `arxiv.Client.results()` returned an empty iterator.

    Distinguishes a permanent 'no record' result from a retryable HTTPError so
    the tenacity loop doesn't retry on it.
    """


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
    # /abs/<id>, /pdf/<id>[.pdf]
    if path.startswith("abs/") or path.startswith("pdf/"):
        return _looks_like_id(_strip_pdf_suffix(path.split("/", 1)[1]))
    # bare id (rare; arxiv.org/<id>)
    return _looks_like_id(_strip_pdf_suffix(path))


def _strip_pdf_suffix(s: str) -> str:
    return s[:-4] if s.endswith(".pdf") else s


def _looks_like_id(candidate: str) -> bool:
    return bool(_NEW_ID_RE.match(candidate) or _OLD_ID_RE.match(candidate))


def extract_arxiv_id(url: str) -> str:
    """Extract the canonical (version-stripped) arXiv ID from a URL.

    Public — `orchestrator.normalize_url` calls this to canonicalise arXiv
    URLs. Raises ``ValueError`` if the URL has no recognisable ID.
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


def _format_content(
    *,
    arxiv_id: str,
    title: str,
    authors: list[str],
    published: str,
    primary_category: str,
    categories: list[str],
    abstract: str,
    body_md: str,
) -> str:
    other = [c for c in categories if c != primary_category]
    cat_line = primary_category
    if other:
        cat_line += f" ({', '.join(other)})"

    return (
        f"# {title}\n\n"
        f"**Authors:** {', '.join(authors)}\n"
        f"**Published:** {published}\n"
        f"**Categories:** {cat_line}\n"
        f"**arXiv:** {arxiv_id}\n\n"
        f"## Abstract\n\n"
        f"{abstract.strip()}\n\n"
        f"---\n\n"
        f"{body_md.strip()}\n"
    )


def _emit_retry_log(
    *,
    url: str,
    attempts: int,
    total_wait_ms: int,
    final_status: str,
    error_class: str,
) -> None:
    """Emit one structured fetch_retry record per fetch call.

    The future Frontdoor effectiveness substrate joins on event="fetch_retry";
    schema: (url, source, attempts, total_wait_ms, final_status, error_class).
    """
    logger.info(
        "fetch_retry source=arxiv status=%s attempts=%d wait_ms=%d",
        final_status,
        attempts,
        total_wait_ms,
        extra={
            "event": "fetch_retry",
            "source": "arxiv",
            "url": url,
            "attempts": attempts,
            "total_wait_ms": total_wait_ms,
            "final_status": final_status,
            "error_class": error_class,
        },
    )


def fetch(url: str) -> FetchResult:
    """Fetch arXiv paper as markdown (metadata header + full PDF body).

    Tier function — matches the ``Callable[[str], FetchResult]`` contract used
    by the orchestrator. The arxiv-rate-limited metadata call is serialised
    process-wide via ``_ARXIV_SEMAPHORE``; the PDF render runs outside the
    semaphore so concurrent voice turns don't block each other on LlamaParse.
    """
    return _fetch_inner(url)


def _fetch_inner(url: str) -> FetchResult:
    attempts = 0

    try:
        arxiv_id = extract_arxiv_id(url)
    except ValueError as exc:
        _emit_retry_log(
            url=url,
            attempts=0,
            total_wait_ms=0,
            final_status="permanent-error",
            error_class=type(exc).__name__,
        )
        return FetchResult(error=str(exc))

    client = arxiv.Client(num_retries=1, delay_seconds=3)

    def _attempt_metadata() -> "arxiv.Result":
        nonlocal attempts
        attempts += 1
        results = client.results(arxiv.Search(id_list=[arxiv_id]))
        try:
            return next(results)
        except StopIteration:
            raise _NoArxivRecord(arxiv_id)

    # Time only the tenacity loop — PDF render below is excluded so the
    # log's total_wait_ms reflects retry-budget consumption, not unrelated
    # extractor latency.
    t_retry_start = time.monotonic()
    # Semaphore wraps only the arxiv-rate-limited block, not the PDF
    # render — voice turn B should be able to render its PDF while
    # voice turn A is still serialised on arxiv metadata.
    with _ARXIV_SEMAPHORE:
        try:
            for attempt in Retrying(
                retry=retry_if_exception_type(arxiv.HTTPError),
                stop=stop_after_delay(_RETRY_STOP_AFTER_SECONDS),
                wait=wait_exponential_jitter(
                    initial=_RETRY_WAIT_INITIAL, max=_RETRY_WAIT_MAX
                ),
                reraise=True,
            ):
                with attempt:
                    paper = _attempt_metadata()
        except _NoArxivRecord:
            retry_ms = int((time.monotonic() - t_retry_start) * 1000)
            logger.warning("arxiv tier: no results for id %s", arxiv_id)
            _emit_retry_log(
                url=url,
                attempts=attempts,
                total_wait_ms=retry_ms,
                final_status="not-found",
                error_class="NoArxivRecord",
            )
            return FetchResult(error=f"no arXiv record for {arxiv_id}")
        except arxiv.HTTPError as exc:
            retry_ms = int((time.monotonic() - t_retry_start) * 1000)
            reason = f"{type(exc).__name__}: {exc}"[:300]
            logger.error("arxiv tier: retry budget exhausted for %s — %s", url, reason)
            _emit_retry_log(
                url=url,
                attempts=attempts,
                total_wait_ms=retry_ms,
                final_status="retry-budget-exhausted",
                error_class=type(exc).__name__,
            )
            return FetchResult(error=reason)

    # Successful metadata fetch — emit the retry log BEFORE the PDF render
    # so total_wait_ms isn't polluted by LlamaParse latency.
    retry_ms = int((time.monotonic() - t_retry_start) * 1000)
    final_status = "success-first-try" if attempts <= 1 else "success-after-retry"
    _emit_retry_log(
        url=url,
        attempts=attempts,
        total_wait_ms=retry_ms,
        final_status=final_status,
        error_class="",
    )

    title = paper.title.strip()
    authors = [a.name for a in paper.authors]
    abstract = paper.summary.strip()
    published = paper.published.date().isoformat() if paper.published else ""
    pdf_url = paper.pdf_url
    if not pdf_url:
        return FetchResult(error=f"no pdf_url for {arxiv_id}")

    # Narrow catch — extract_pdf_markdown's only documented failure shape is
    # ValueError ("no provider produced markdown"). Anything else propagates
    # to the orchestrator's tier-level catch at orchestrator.py:251-266.
    try:
        body_md, provider = extract_pdf_markdown(
            pdf_url, tier=settings.llama_parse_tier_arxiv
        )
    except ValueError as exc:
        return FetchResult(error=f"{type(exc).__name__}: {exc}"[:300])

    logger.info(
        "arxiv tier: extracted PDF via %s (tier=%s)",
        provider,
        settings.llama_parse_tier_arxiv,
    )

    content = _format_content(
        arxiv_id=arxiv_id,
        title=title,
        authors=authors,
        published=published,
        primary_category=paper.primary_category or "",
        categories=list(paper.categories or []),
        abstract=abstract,
        body_md=body_md,
    )
    return FetchResult(
        content=content,
        title=title,
        author=", ".join(authors),
    )
