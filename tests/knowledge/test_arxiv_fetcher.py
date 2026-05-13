# tests/knowledge/test_arxiv_fetcher.py
# Unit tests for the arXiv fetcher tier and orchestrator routing.
# All network calls (arxiv API + httpx PDF download) are mocked.

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import httpx
import pytest

from knowledge.fetcher import arxiv_fetcher
from knowledge.fetcher.arxiv_fetcher import (
    extract_arxiv_id,
    is_arxiv_url,
)
from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url

# ---------------------------------------------------------------------------
# is_arxiv_url
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.org/abs/2401.12345",
        "https://arxiv.org/abs/2401.12345v2",
        "https://arxiv.org/pdf/2401.12345.pdf",
        "https://arxiv.org/pdf/2401.12345v3.pdf",
        "https://www.arxiv.org/abs/2401.12345",
        "https://export.arxiv.org/abs/2401.12345",
        "https://arxiv.org/abs/cs.LG/0501001",
        "https://arxiv.org/pdf/cs.LG/0501001v1.pdf",
        # Trailing slash (real arXiv UI emits these)
        "https://arxiv.org/abs/2401.12345/",
        # Real arXiv UI link with context query string
        "https://arxiv.org/abs/2401.12345?context=cs.LG",
        # PDF URL without .pdf suffix (also valid on arXiv)
        "https://arxiv.org/pdf/2401.12345",
        # Uppercase host
        "https://ARXIV.ORG/abs/2401.12345",
    ],
)
def test_is_arxiv_url_positive(url: str) -> None:
    assert is_arxiv_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.com/abs/2401.12345",
        "https://medium.com/abs/2401.12345",
        "https://arxiv.org/help",
        "https://arxiv.org/",
        "https://arxiv.org/format/2401.12345",  # format/ page is not abs/pdf
        "https://arxiv.org/abs/not-an-id",
        "not a url",
    ],
)
def test_is_arxiv_url_negative(url: str) -> None:
    assert not is_arxiv_url(url)


# ---------------------------------------------------------------------------
# extract_arxiv_id
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://arxiv.org/abs/2401.12345", "2401.12345"),
        ("https://arxiv.org/abs/2401.12345v3", "2401.12345"),
        ("https://arxiv.org/pdf/2401.12345.pdf", "2401.12345"),
        ("https://arxiv.org/pdf/2401.12345v2.pdf", "2401.12345"),
        ("https://arxiv.org/abs/cs.LG/0501001", "cs.LG/0501001"),
        ("https://arxiv.org/abs/cs.LG/0501001v2", "cs.LG/0501001"),
        ("https://arxiv.org/abs/2401.1234", "2401.1234"),  # 4-digit new-style
        ("https://arxiv.org/abs/2401.12345/", "2401.12345"),  # trailing slash
        ("https://arxiv.org/abs/2401.12345?context=cs.LG", "2401.12345"),
        ("https://arxiv.org/pdf/2401.12345", "2401.12345"),  # pdf path, no .pdf
    ],
)
def test_extract_arxiv_id(url: str, expected: str) -> None:
    assert extract_arxiv_id(url) == expected


def test_extract_arxiv_id_invalid() -> None:
    with pytest.raises(ValueError):
        extract_arxiv_id("https://arxiv.org/abs/not-an-id")


# ---------------------------------------------------------------------------
# source_key routing + normalisation
# ---------------------------------------------------------------------------


def test_source_key_for_arxiv() -> None:
    assert source_key_for_url("https://arxiv.org/abs/2401.12345") == "arxiv"
    assert source_key_for_url("https://arxiv.org/pdf/2401.12345v2.pdf") == "arxiv"


def test_normalize_url_folds_arxiv_pdf_to_abs() -> None:
    canonical = "https://arxiv.org/abs/2401.12345"
    assert normalize_url("https://arxiv.org/pdf/2401.12345v2.pdf") == canonical
    assert normalize_url("https://arxiv.org/abs/2401.12345v2") == canonical
    assert normalize_url("https://arxiv.org/pdf/2401.12345.pdf") == canonical
    # Trailing slashes and case variants should collapse to the same key.
    assert normalize_url("https://arxiv.org/abs/2401.12345/") == canonical
    assert normalize_url("https://ARXIV.ORG/abs/2401.12345") == canonical
    # Query strings (context=...) are stripped during canonicalisation.
    assert normalize_url("https://arxiv.org/abs/2401.12345?context=cs.LG") == canonical


# ---------------------------------------------------------------------------
# fetch — happy path + error paths
# ---------------------------------------------------------------------------


def _mock_paper(
    *,
    title: str = "Attention Is All You Need",
    authors: list[str] | None = None,
    abstract: str = "A neural network.",
    pdf_url: str = "https://arxiv.org/pdf/1706.03762v1.pdf",
    primary_category: str = "cs.CL",
    categories: list[str] | None = None,
) -> MagicMock:
    paper = MagicMock()
    paper.title = title
    paper.authors = [
        MagicMock(name=n) for n in (authors or ["A. Vaswani", "N. Shazeer"])
    ]
    # MagicMock(name=...) sets the mock's name, not its `.name` attribute. Override:
    for m, n in zip(paper.authors, authors or ["A. Vaswani", "N. Shazeer"]):
        m.name = n
    paper.summary = abstract
    paper.published = datetime(2017, 6, 12, tzinfo=timezone.utc)
    paper.pdf_url = pdf_url
    paper.primary_category = primary_category
    paper.categories = categories or ["cs.CL", "cs.LG"]
    return paper


@patch("knowledge.fetcher.arxiv_fetcher.httpx.get")
def test_fetch_happy_path(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, content=b"%PDF-1.4 fake pdf")

    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])

    body = "## Section 1\n\nMain body text from the PDF.\n"

    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"), patch(
        "pymupdf4llm.to_markdown", return_value=body
    ):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")

    assert result.error == ""
    assert "# Attention Is All You Need" in result.content
    assert "**Authors:** A. Vaswani, N. Shazeer" in result.content
    assert "**Published:** 2017-06-12" in result.content
    assert "**Categories:** cs.CL (cs.LG)" in result.content
    assert "**arXiv:** 1706.03762" in result.content
    assert "## Abstract" in result.content
    assert "A neural network." in result.content
    assert "Main body text from the PDF." in result.content
    assert result.title == "Attention Is All You Need"
    assert result.author == "A. Vaswani, N. Shazeer"


def test_fetch_no_results() -> None:
    mock_client = MagicMock()
    mock_client.results.return_value = iter([])
    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/2401.99999")
    assert result.content == ""
    assert "no arXiv record" in result.error


@patch("knowledge.fetcher.arxiv_fetcher.httpx.get")
def test_fetch_pdf_http_error(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=404, content=b"")

    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])

    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")

    assert result.content == ""
    assert "HTTP 404" in result.error


@patch("knowledge.fetcher.arxiv_fetcher.httpx.get")
def test_fetch_timeout(mock_get: MagicMock) -> None:
    mock_get.side_effect = httpx.TimeoutException("timed out")

    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])

    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")

    assert result.content == ""
    assert result.error == "TimeoutException"


def test_fetch_invalid_url() -> None:
    result = arxiv_fetcher.fetch("https://arxiv.org/abs/not-an-id")
    assert result.content == ""
    assert "not a recognisable arXiv ID" in result.error


@patch("knowledge.fetcher.arxiv_fetcher.httpx.get")
def test_fetch_empty_markdown(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(status_code=200, content=b"%PDF-1.4")

    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])

    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"), patch(
        "pymupdf4llm.to_markdown", return_value=""
    ):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")

    assert result.content == ""
    assert "empty markdown" in result.error
