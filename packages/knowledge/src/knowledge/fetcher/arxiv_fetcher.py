# knowledge/fetcher/arxiv_fetcher.py
# arXiv tier — metadata via the `arxiv` PyPI client, PDF → markdown via pymupdf4llm.
#
# Module named `arxiv_fetcher` (not `arxiv`) to avoid shadowing the PyPI package.

import logging
import re
import tempfile

from urllib.parse import urlparse

import httpx

from .data_models import FetchResult

logger = logging.getLogger(__name__)

_ARXIV_HOSTS = ("arxiv.org", "www.arxiv.org", "export.arxiv.org")

# New-style ID: 4 digits + '.' + 4-5 digits, optional version (vN).
# Old-style ID: archive/subject-class slug + '/' + 7 digits, optional version.
_NEW_ID_RE = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$")
_OLD_ID_RE = re.compile(r"^([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


def is_arxiv_url(url: str) -> bool:
    """Return True if ``url`` points at an arXiv abstract or PDF page."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if host not in _ARXIV_HOSTS:
        return False
    path = parsed.path.lstrip("/")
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


def _extract_arxiv_id(url: str) -> str:
    """Extract the canonical (version-stripped) arXiv ID from a URL.

    Raises ``ValueError`` if the URL has no recognisable ID.
    """
    parsed = urlparse(url)
    path = parsed.path.lstrip("/")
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


def fetch(url: str) -> FetchResult:
    """Fetch arXiv paper as markdown (metadata header + full PDF body).

    Tier function — matches the ``Callable[[str], FetchResult]`` contract used
    by the orchestrator. Catches everything; returns ``FetchResult(error=...)``
    on failure so the orchestrator can try the next tier.
    """
    # Imports here so that environments that never fetch an arXiv URL don't pay
    # the pymupdf import cost (PyMuPDF is heavy).
    try:
        import arxiv
        import pymupdf4llm
    except ImportError as exc:
        reason = f"{type(exc).__name__}: {exc}"[:300]
        logger.error("arxiv tier: missing dependency — %s", reason)
        return FetchResult(error=reason)

    try:
        arxiv_id = _extract_arxiv_id(url)
    except ValueError as exc:
        return FetchResult(error=str(exc))

    try:
        client = arxiv.Client()
        results = client.results(arxiv.Search(id_list=[arxiv_id]))
        try:
            paper = next(results)
        except StopIteration:
            logger.warning("arxiv tier: no results for id %s", arxiv_id)
            return FetchResult(error=f"no arXiv record for {arxiv_id}")

        title = paper.title.strip()
        authors = [a.name for a in paper.authors]
        abstract = paper.summary.strip()
        published = paper.published.date().isoformat() if paper.published else ""
        pdf_url = paper.pdf_url
        if not pdf_url:
            return FetchResult(error=f"no pdf_url for {arxiv_id}")

        resp = httpx.get(pdf_url, follow_redirects=True, timeout=60)
        if resp.status_code >= 400:
            logger.warning("arxiv tier: PDF HTTP %d for %s", resp.status_code, pdf_url)
            return FetchResult(error=f"HTTP {resp.status_code}")

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
            tmp.write(resp.content)
            tmp.flush()
            body_md = pymupdf4llm.to_markdown(tmp.name)

        if not body_md.strip():
            return FetchResult(error="empty markdown from pymupdf4llm")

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

    except httpx.TimeoutException:
        logger.warning("arxiv tier: timeout for %s", url)
        return FetchResult(error="TimeoutException")
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"[:300]
        logger.error("arxiv tier: error for %s — %s", url, reason, exc_info=True)
        return FetchResult(error=reason)
