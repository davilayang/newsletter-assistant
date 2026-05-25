# tests/knowledge/test_arxiv_fetcher.py
# Unit tests for the arXiv fetcher tier and orchestrator routing.
# All network calls (arxiv API + httpx PDF download) are mocked.

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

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


def test_fetch_happy_path() -> None:
    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])

    body = "## Section 1\n\nMain body text from the PDF.\n"

    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"), patch(
        "knowledge.fetcher.arxiv_fetcher.extract_pdf_markdown",
        return_value=(body, "llamaparse"),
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


def test_fetch_passes_arxiv_tier_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(arxiv_fetcher.settings, "llama_parse_tier_arxiv", "agentic")

    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])

    spy = MagicMock(return_value=("body md", "llamaparse"))
    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"), patch(
        "knowledge.fetcher.arxiv_fetcher.extract_pdf_markdown", spy
    ):
        arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")

    spy.assert_called_once()
    assert spy.call_args.kwargs["tier"] == "agentic"


def test_fetch_no_results() -> None:
    mock_client = MagicMock()
    mock_client.results.return_value = iter([])
    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/2401.99999")
    assert result.content == ""
    assert "no arXiv record" in result.error


def test_fetch_invalid_url() -> None:
    result = arxiv_fetcher.fetch("https://arxiv.org/abs/not-an-id")
    assert result.content == ""
    assert "not a recognisable arXiv ID" in result.error


def test_fetch_extract_all_providers_fail() -> None:
    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])

    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"), patch(
        "knowledge.fetcher.arxiv_fetcher.extract_pdf_markdown",
        side_effect=ValueError("no provider produced markdown"),
    ):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")

    assert result.content == ""
    assert "no provider produced markdown" in result.error


# ---------------------------------------------------------------------------
# Module semaphore — serialises concurrent calls in-process
# ---------------------------------------------------------------------------


def test_module_semaphore_exists_and_is_singleton() -> None:
    """Two imports of the module return the same semaphore object."""
    from knowledge.fetcher import arxiv_fetcher as a1
    from knowledge.fetcher import arxiv_fetcher as a2

    assert a1._ARXIV_SEMAPHORE is a2._ARXIV_SEMAPHORE
    # threading.Semaphore exposes _value (the current count); start state = 1
    assert a1._ARXIV_SEMAPHORE._value == 1


def test_fetch_releases_semaphore_on_happy_path() -> None:
    """The semaphore wraps the metadata loop; after a successful fetch it
    must be released (count back to 1).

    Note: invalid-URL paths short-circuit BEFORE acquiring the semaphore in
    the final design (semaphore lives inside _fetch_inner around the
    tenacity loop, not around the whole fetch). So we only assert on paths
    that actually acquire it.
    """
    from knowledge.fetcher import arxiv_fetcher

    sem = arxiv_fetcher._ARXIV_SEMAPHORE
    assert sem._value == 1, "semaphore should start at count=1"

    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])
    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"), patch(
        "knowledge.fetcher.arxiv_fetcher.extract_pdf_markdown",
        return_value=("body", "llamaparse"),
    ):
        arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")
    assert sem._value == 1, "semaphore leaked on happy path"


# ---------------------------------------------------------------------------
# Tenacity retry — bounded outer cap on transient arxiv errors
# ---------------------------------------------------------------------------


def test_fetch_recovers_after_transient_429() -> None:
    """First arxiv call raises HTTPError(429); second succeeds → fetch returns
    content. No error surfaced to caller."""
    import arxiv as arxiv_pkg

    paper = _mock_paper()

    # Build a results-iterator factory that fails the first time and succeeds
    # the second. arxiv.Client.results() returns a generator; tenacity will
    # re-call our wrapper, which re-asks the client.
    call_count = {"n": 0}

    def flaky_results(_search):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise arxiv_pkg.HTTPError("https://export.arxiv.org/api/query", 1, 429)
        return iter([paper])

    mock_client = MagicMock()
    mock_client.results.side_effect = flaky_results

    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"), patch(
        "knowledge.fetcher.arxiv_fetcher.extract_pdf_markdown",
        return_value=("body", "llamaparse"),
    ):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")

    assert result.error == ""
    assert "Attention Is All You Need" in result.content
    assert call_count["n"] == 2, "expected one retry after the 429"


def test_fetch_gives_up_when_budget_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All retries raise HTTPError(429); fetch returns FetchResult with an
    error mentioning HTTPError. Total wall time bounded by stop_after_delay."""
    import time

    import arxiv as arxiv_pkg

    # Shrink the cap for the test so we don't sleep 15s.
    monkeypatch.setattr(arxiv_fetcher, "_RETRY_STOP_AFTER_SECONDS", 2)
    monkeypatch.setattr(arxiv_fetcher, "_RETRY_WAIT_INITIAL", 0.1)
    monkeypatch.setattr(arxiv_fetcher, "_RETRY_WAIT_MAX", 0.3)

    call_count = {"n": 0}

    def always_429(_search):
        call_count["n"] += 1
        raise arxiv_pkg.HTTPError(
            "https://export.arxiv.org/api/query", call_count["n"], 429
        )

    mock_client = MagicMock()
    mock_client.results.side_effect = always_429

    t0 = time.monotonic()
    with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"):
        result = arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")
    elapsed = time.monotonic() - t0

    assert result.content == ""
    assert "HTTPError" in result.error or "429" in result.error
    assert call_count["n"] >= 2, "expected at least one retry attempt"
    assert elapsed < 5.0, f"retry budget should be bounded; took {elapsed:.1f}s"


# ---------------------------------------------------------------------------
# fetch_retry log — joinable counter for future substrate
# ---------------------------------------------------------------------------


def _capture_fetch_retry_logs(caplog: pytest.LogCaptureFixture) -> list[dict]:
    """Pull the structured `extra` dict off each fetch_retry log record."""
    records = [r for r in caplog.records if getattr(r, "event", None) == "fetch_retry"]
    return [
        {
            "url": r.url,
            "source": r.source,
            "attempts": r.attempts,
            "total_wait_ms": r.total_wait_ms,
            "final_status": r.final_status,
            "error_class": r.error_class,
        }
        for r in records
    ]


def test_fetch_retry_log_success_first_try(
    caplog: pytest.LogCaptureFixture,
) -> None:
    paper = _mock_paper()
    mock_client = MagicMock()
    mock_client.results.return_value = iter([paper])
    with caplog.at_level("INFO", logger="knowledge.fetcher.arxiv_fetcher"):
        with patch("arxiv.Client", return_value=mock_client), patch(
            "arxiv.Search"
        ), patch(
            "knowledge.fetcher.arxiv_fetcher.extract_pdf_markdown",
            return_value=("body", "llamaparse"),
        ):
            arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")
    logs = _capture_fetch_retry_logs(caplog)
    assert len(logs) == 1
    log = logs[0]
    assert log["source"] == "arxiv"
    assert log["url"] == "https://arxiv.org/abs/1706.03762"
    assert log["attempts"] == 1
    assert log["final_status"] == "success-first-try"
    assert log["error_class"] == ""


def test_fetch_retry_log_success_after_retry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import arxiv as arxiv_pkg

    paper = _mock_paper()
    call_count = {"n": 0}

    def flaky(_search):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise arxiv_pkg.HTTPError("u", 1, 429)
        return iter([paper])

    mock_client = MagicMock()
    mock_client.results.side_effect = flaky

    with caplog.at_level("INFO", logger="knowledge.fetcher.arxiv_fetcher"):
        with patch("arxiv.Client", return_value=mock_client), patch(
            "arxiv.Search"
        ), patch(
            "knowledge.fetcher.arxiv_fetcher.extract_pdf_markdown",
            return_value=("body", "llamaparse"),
        ):
            arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")
    logs = _capture_fetch_retry_logs(caplog)
    assert len(logs) == 1
    log = logs[0]
    assert log["attempts"] == 2
    assert log["final_status"] == "success-after-retry"
    assert log["error_class"] == ""


def test_fetch_retry_log_budget_exhausted(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import arxiv as arxiv_pkg

    monkeypatch.setattr(arxiv_fetcher, "_RETRY_STOP_AFTER_SECONDS", 2)
    monkeypatch.setattr(arxiv_fetcher, "_RETRY_WAIT_INITIAL", 0.1)
    monkeypatch.setattr(arxiv_fetcher, "_RETRY_WAIT_MAX", 0.3)

    mock_client = MagicMock()
    mock_client.results.side_effect = arxiv_pkg.HTTPError("u", 1, 429)

    with caplog.at_level("INFO", logger="knowledge.fetcher.arxiv_fetcher"):
        with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"):
            arxiv_fetcher.fetch("https://arxiv.org/abs/1706.03762")
    logs = _capture_fetch_retry_logs(caplog)
    assert len(logs) == 1
    log = logs[0]
    assert log["final_status"] == "retry-budget-exhausted"
    assert log["error_class"] == "HTTPError"
    assert log["attempts"] >= 2


def test_fetch_retry_log_not_found(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """arxiv.Client returns empty iterator → final_status='not-found'.

    `not-found` is distinct from `permanent-error` (arXiv responded 200 OK;
    the paper just doesn't exist). The Frontdoor substrate will join on
    this to separate "would more retries have helped?" (no — no record
    exists) from real fetch failures.
    """
    mock_client = MagicMock()
    mock_client.results.return_value = iter([])
    with caplog.at_level("INFO", logger="knowledge.fetcher.arxiv_fetcher"):
        with patch("arxiv.Client", return_value=mock_client), patch("arxiv.Search"):
            arxiv_fetcher.fetch("https://arxiv.org/abs/2401.99999")
    logs = _capture_fetch_retry_logs(caplog)
    assert len(logs) == 1
    log = logs[0]
    assert log["final_status"] == "not-found"
    assert log["error_class"] == "NoArxivRecord"
    assert log["attempts"] == 1


def test_fetch_retry_log_permanent_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Invalid arXiv ID → permanent error, single attempt, no retry."""
    with caplog.at_level("INFO", logger="knowledge.fetcher.arxiv_fetcher"):
        arxiv_fetcher.fetch("https://arxiv.org/abs/not-an-id")
    logs = _capture_fetch_retry_logs(caplog)
    assert len(logs) == 1
    log = logs[0]
    assert log["final_status"] == "permanent-error"
    assert log["attempts"] == 0  # never made an arxiv call
    assert "ValueError" in log["error_class"] or log["error_class"] == "ValueError"
