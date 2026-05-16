# tests/knowledge/test_pdf_extract.py
# Unit tests for the LlamaParse REST → pymupdf4llm fallback PDF extractor.
# All HTTP calls are mocked — no network access.

from unittest.mock import MagicMock

import pytest

from knowledge.fetcher import pdf_extract
from knowledge.fetcher.pdf_extract import extract_pdf_markdown

_URL = "https://example.com/x.pdf"


def _llamaparse_post_mock(
    status_code: int = 200, *, job_id: str = "job-1"
) -> MagicMock:
    return MagicMock(
        status_code=status_code,
        json=MagicMock(return_value={"id": job_id, "status": "PENDING"}),
    )


def _llamaparse_get_mock(payload: dict) -> MagicMock:
    return MagicMock(status_code=200, json=MagicMock(return_value=payload))


# ---------------------------------------------------------------------------
# Cycle 3 — LlamaParse happy path
# ---------------------------------------------------------------------------


def test_llamaparse_returns_markdown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_extract.settings, "llama_cloud_api_key", "fake-key")
    monkeypatch.setattr(
        pdf_extract, "_llamaparse_call", lambda url, tier: "# title\n\nbody"
    )

    md, provider = extract_pdf_markdown(_URL, tier="cost_effective")

    assert md == "# title\n\nbody"
    assert provider == "llamaparse"


def test_llamaparse_post_then_poll_returns_markdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pdf_extract.settings, "llama_cloud_api_key", "fake-key")

    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.post.return_value = _llamaparse_post_mock(200, job_id="pjb-abc")
    client.get.side_effect = [
        _llamaparse_get_mock({"job": {"status": "PENDING"}, "markdown_full": None}),
        _llamaparse_get_mock({"job": {"status": "COMPLETED"}, "markdown_full": "# md"}),
    ]
    monkeypatch.setattr(pdf_extract.httpx, "Client", MagicMock(return_value=client))
    # Make polling sleep a no-op so the test is fast.
    monkeypatch.setattr(pdf_extract.time, "sleep", lambda _s: None)

    md, provider = extract_pdf_markdown(_URL, tier="agentic")

    assert (md, provider) == ("# md", "llamaparse")
    # Tier is forwarded into the POST body.
    posted_kwargs = client.post.call_args.kwargs
    assert posted_kwargs["json"]["tier"] == "agentic"
    assert posted_kwargs["json"]["source_url"] == _URL


# ---------------------------------------------------------------------------
# Cycle 4 — pymupdf fallback when LlamaParse returns empty
# ---------------------------------------------------------------------------


def test_llamaparse_failure_falls_back_to_pymupdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pdf_extract, "_llamaparse_call", lambda url, tier: "")
    monkeypatch.setattr(pdf_extract, "_pymupdf4llm_call", lambda url, tier: "# body")

    assert extract_pdf_markdown(_URL) == ("# body", "pymupdf4llm")


def test_pymupdf_downloads_and_renders(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_extract, "_llamaparse_call", lambda url, tier: "")

    resp = MagicMock(status_code=200, content=b"%PDF-1.4 fake")
    monkeypatch.setattr(pdf_extract.httpx, "get", MagicMock(return_value=resp))

    fake_pymupdf = MagicMock()
    fake_pymupdf.to_markdown.return_value = "# body"
    monkeypatch.setitem(__import__("sys").modules, "pymupdf4llm", fake_pymupdf)

    md, provider = extract_pdf_markdown(_URL)

    assert (md, provider) == ("# body", "pymupdf4llm")
    fake_pymupdf.to_markdown.assert_called_once()


def test_pymupdf_http_error_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_extract, "_llamaparse_call", lambda url, tier: "")
    resp = MagicMock(status_code=404, content=b"")
    monkeypatch.setattr(pdf_extract.httpx, "get", MagicMock(return_value=resp))

    with pytest.raises(ValueError, match="no provider produced markdown"):
        extract_pdf_markdown(_URL)


# ---------------------------------------------------------------------------
# Cycle 5 — Missing API key skips LlamaParse entirely
# ---------------------------------------------------------------------------


def test_no_llama_key_skips_llamaparse_entirely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pdf_extract.settings, "llama_cloud_api_key", "")
    spy_client = MagicMock()
    monkeypatch.setattr(pdf_extract.httpx, "Client", spy_client)
    monkeypatch.setattr(pdf_extract, "_pymupdf4llm_call", lambda url, tier: "# body")

    md, provider = extract_pdf_markdown(_URL)

    assert (md, provider) == ("# body", "pymupdf4llm")
    spy_client.assert_not_called()


# ---------------------------------------------------------------------------
# Cycle 6 — Both providers fail
# ---------------------------------------------------------------------------


def test_both_providers_fail_raises_valueerror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pdf_extract, "_llamaparse_call", lambda url, tier: "")
    monkeypatch.setattr(pdf_extract, "_pymupdf4llm_call", lambda url, tier: "")

    with pytest.raises(ValueError, match="no provider produced markdown"):
        extract_pdf_markdown(_URL)


# ---------------------------------------------------------------------------
# Cycle 6b — LlamaParse polling-timeout falls back
# ---------------------------------------------------------------------------


def test_llamaparse_poll_timeout_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pdf_extract.settings, "llama_cloud_api_key", "fake-key")

    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.post.return_value = _llamaparse_post_mock(200)
    # Every poll returns RUNNING, never COMPLETED — timeout path.
    client.get.return_value = _llamaparse_get_mock(
        {"job": {"status": "RUNNING"}, "markdown_full": None}
    )
    monkeypatch.setattr(pdf_extract.httpx, "Client", MagicMock(return_value=client))
    monkeypatch.setattr(pdf_extract.time, "sleep", lambda _s: None)
    # Force the budget to elapse on the second monotonic() reading.
    times = iter([0.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(pdf_extract.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(pdf_extract, "_pymupdf4llm_call", lambda url, tier: "# md")

    md, provider = extract_pdf_markdown(_URL)

    assert (md, provider) == ("# md", "pymupdf4llm")


# ---------------------------------------------------------------------------
# Additional REST-shape paths
# ---------------------------------------------------------------------------


def test_llamaparse_429_on_submit_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_extract.settings, "llama_cloud_api_key", "fake-key")

    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.post.return_value = MagicMock(
        status_code=429, json=MagicMock(return_value={})
    )
    monkeypatch.setattr(pdf_extract.httpx, "Client", MagicMock(return_value=client))
    monkeypatch.setattr(pdf_extract, "_pymupdf4llm_call", lambda url, tier: "# md")

    md, provider = extract_pdf_markdown(_URL)

    assert (md, provider) == ("# md", "pymupdf4llm")
    client.get.assert_not_called()


def test_llamaparse_job_failed_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_extract.settings, "llama_cloud_api_key", "fake-key")

    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.post.return_value = _llamaparse_post_mock(200)
    client.get.return_value = _llamaparse_get_mock(
        {"job": {"status": "FAILED", "error_message": "bad pdf"}, "markdown_full": None}
    )
    monkeypatch.setattr(pdf_extract.httpx, "Client", MagicMock(return_value=client))
    monkeypatch.setattr(pdf_extract.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pdf_extract, "_pymupdf4llm_call", lambda url, tier: "# md")

    md, provider = extract_pdf_markdown(_URL)

    assert (md, provider) == ("# md", "pymupdf4llm")


def test_llamaparse_completed_empty_markdown_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pdf_extract.settings, "llama_cloud_api_key", "fake-key")

    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.post.return_value = _llamaparse_post_mock(200)
    client.get.return_value = _llamaparse_get_mock(
        {"job": {"status": "COMPLETED"}, "markdown_full": ""}
    )
    monkeypatch.setattr(pdf_extract.httpx, "Client", MagicMock(return_value=client))
    monkeypatch.setattr(pdf_extract.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pdf_extract, "_pymupdf4llm_call", lambda url, tier: "# md")

    md, provider = extract_pdf_markdown(_URL)

    assert (md, provider) == ("# md", "pymupdf4llm")
