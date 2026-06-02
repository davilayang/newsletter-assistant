# tests/knowledge/test_pdf_extract.py
# Unit tests for the pymupdf4llm PDF extractor. All HTTP calls are mocked.

import sys

from unittest.mock import MagicMock

import pytest

from knowledge.fetcher import pdf_extract
from knowledge.fetcher.pdf_extract import extract_pdf_markdown

_URL = "https://example.com/x.pdf"


def _patch_pymupdf(monkeypatch: pytest.MonkeyPatch, *, returns: str) -> MagicMock:
    fake_pymupdf = MagicMock()
    fake_pymupdf.to_markdown.return_value = returns
    monkeypatch.setitem(sys.modules, "pymupdf4llm", fake_pymupdf)
    monkeypatch.setattr(pdf_extract, "pymupdf4llm", fake_pymupdf)
    return fake_pymupdf


def test_downloads_and_renders(monkeypatch: pytest.MonkeyPatch) -> None:
    resp = MagicMock(status_code=200, content=b"%PDF-1.4 fake")
    monkeypatch.setattr(pdf_extract.httpx, "get", MagicMock(return_value=resp))
    pymupdf = _patch_pymupdf(monkeypatch, returns="# title\n\nbody")

    md = extract_pdf_markdown(_URL)

    assert md == "# title\n\nbody"
    pymupdf.to_markdown.assert_called_once()


def test_http_error_raises_valueerror(monkeypatch: pytest.MonkeyPatch) -> None:
    resp = MagicMock(status_code=404, content=b"")
    monkeypatch.setattr(pdf_extract.httpx, "get", MagicMock(return_value=resp))
    _patch_pymupdf(monkeypatch, returns="should-not-be-called")

    with pytest.raises(ValueError, match="HTTP 404"):
        extract_pdf_markdown(_URL)


def test_download_exception_raises_valueerror(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.setattr(
        pdf_extract.httpx,
        "get",
        MagicMock(side_effect=httpx.ConnectError("boom")),
    )
    _patch_pymupdf(monkeypatch, returns="should-not-be-called")

    with pytest.raises(ValueError, match="download failed"):
        extract_pdf_markdown(_URL)


def test_render_exception_raises_valueerror(monkeypatch: pytest.MonkeyPatch) -> None:
    resp = MagicMock(status_code=200, content=b"%PDF-1.4 fake")
    monkeypatch.setattr(pdf_extract.httpx, "get", MagicMock(return_value=resp))

    fake_pymupdf = MagicMock()
    fake_pymupdf.to_markdown.side_effect = RuntimeError("broken pdf")
    monkeypatch.setitem(sys.modules, "pymupdf4llm", fake_pymupdf)
    monkeypatch.setattr(pdf_extract, "pymupdf4llm", fake_pymupdf)

    with pytest.raises(ValueError, match="render failed"):
        extract_pdf_markdown(_URL)


def test_empty_markdown_raises_valueerror(monkeypatch: pytest.MonkeyPatch) -> None:
    resp = MagicMock(status_code=200, content=b"%PDF-1.4 fake")
    monkeypatch.setattr(pdf_extract.httpx, "get", MagicMock(return_value=resp))
    _patch_pymupdf(monkeypatch, returns="")

    with pytest.raises(ValueError, match="empty markdown"):
        extract_pdf_markdown(_URL)
