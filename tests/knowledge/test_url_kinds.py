# tests/knowledge/test_url_kinds.py
# Unit tests for URL classifiers + ID extractors in `knowledge.fetcher.url_kinds`,
# plus the related orchestrator routing/normalisation passes. The fetch
# logic itself runs in kp's standalone fetcher service.

import pytest

from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url
from knowledge.fetcher.url_kinds import (
    extract_arxiv_id,
    is_arxiv_url,
)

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
        "https://arxiv.org/abs/2401.12345/",
        "https://arxiv.org/abs/2401.12345?context=cs.LG",
        "https://arxiv.org/pdf/2401.12345",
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
        "https://arxiv.org/format/2401.12345",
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
        ("https://arxiv.org/abs/2401.1234", "2401.1234"),
        ("https://arxiv.org/abs/2401.12345/", "2401.12345"),
        ("https://arxiv.org/abs/2401.12345?context=cs.LG", "2401.12345"),
        ("https://arxiv.org/pdf/2401.12345", "2401.12345"),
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
    assert normalize_url("https://arxiv.org/abs/2401.12345/") == canonical
    assert normalize_url("https://ARXIV.ORG/abs/2401.12345") == canonical
    assert normalize_url("https://arxiv.org/abs/2401.12345?context=cs.LG") == canonical
