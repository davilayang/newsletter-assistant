# tests/knowledge/test_pdf_fetcher.py
# Unit tests for the generic-PDF tier shim. Extractor is mocked.

from unittest.mock import patch

from knowledge.fetcher import pdf_fetcher


def test_fetch_happy_path() -> None:
    with patch(
        "knowledge.fetcher.pdf_fetcher.extract_pdf_markdown",
        return_value="# md",
    ):
        result = pdf_fetcher.fetch("https://example.com/doc.pdf")

    assert result.content == "# md"
    assert result.error == ""


def test_fetch_extractor_failure_returns_error() -> None:
    with patch(
        "knowledge.fetcher.pdf_fetcher.extract_pdf_markdown",
        side_effect=ValueError("pymupdf4llm render failed: broken pdf"),
    ):
        result = pdf_fetcher.fetch("https://example.com/doc.pdf")

    assert result.content == ""
    assert "render failed" in result.error
