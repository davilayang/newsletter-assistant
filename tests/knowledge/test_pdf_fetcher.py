# tests/knowledge/test_pdf_fetcher.py
# Unit tests for the generic-PDF tier shim. All PDF extraction is mocked.

from unittest.mock import MagicMock, patch

import pytest

from knowledge.fetcher import pdf_fetcher


def test_fetch_happy_path() -> None:
    with patch(
        "knowledge.fetcher.pdf_fetcher.extract_pdf_markdown",
        return_value=("# md", "llamaparse"),
    ):
        result = pdf_fetcher.fetch("https://example.com/doc.pdf")

    assert result.content == "# md"
    assert result.error == ""


def test_fetch_passes_pdf_tier_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pdf_fetcher.settings, "llama_parse_tier_pdf", "agentic")
    spy = MagicMock(return_value=("# md", "llamaparse"))
    monkeypatch.setattr(pdf_fetcher, "extract_pdf_markdown", spy)

    pdf_fetcher.fetch("https://example.com/doc.pdf")

    spy.assert_called_once_with("https://example.com/doc.pdf", tier="agentic")


def test_fetch_all_providers_fail_returns_error() -> None:
    with patch(
        "knowledge.fetcher.pdf_fetcher.extract_pdf_markdown",
        side_effect=ValueError("no provider produced markdown"),
    ):
        result = pdf_fetcher.fetch("https://example.com/doc.pdf")

    assert result.content == ""
    assert result.error == "ValueError: no provider produced markdown"
