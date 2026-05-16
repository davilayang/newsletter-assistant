# knowledge/fetcher/pdf_extract.py
# PDF → markdown extraction with LlamaParse REST primary + pymupdf4llm fallback.
#
# Provider chain: each provider takes (url, tier) and returns markdown or "".
# extract_pdf_markdown iterates the chain; first non-empty result wins. Raises
# ValueError if every provider returns empty.

import logging
import tempfile
import time

from collections.abc import Callable
from typing import Literal

import httpx

from core.config import settings

logger = logging.getLogger(__name__)

LlamaTier = Literal["fast", "cost_effective", "agentic", "agentic_plus"]

# Poll cadence: a 2s interval lands within ~1 poll of the typical 3–4s
# completion for `cost_effective` jobs while keeping request volume cheap.
_POLL_INTERVAL_S = 2.0
# Empirical: a 26-page arxiv paper takes ~60s on `agentic_plus` (2026-05-16
# probe). 180s = 3× that observation — enough headroom for larger papers or
# transient server-side slowness without blocking the executor thread
# indefinitely. Beyond 180s a job is almost certainly stuck; pymupdf4llm is
# faster than waiting longer.
_POLL_TIMEOUT_S = 180.0
# Per-request httpx timeout for both submit (cheap, returns fast) and pymupdf
# byte download. 60s covers slow CDNs (e.g. some government sites) while
# failing fast on dead hosts.
_REQUEST_TIMEOUT_S = 60.0


def _poll_job(
    client: httpx.Client,
    job_id: str,
    *,
    max_seconds: float,
    interval: float,
) -> dict:
    """Poll the LlamaParse job until COMPLETED / FAILED / CANCELLED or timeout.

    Returns the final job-response payload (the wrapping `{"job": ..., "markdown_full": ...}`).
    Returns `{}` on timeout, FAILED/CANCELLED status, or any HTTP/JSON error.
    """
    url = f"{settings.llama_cloud_base_url}/api/v2/parse/{job_id}"
    headers = {"Authorization": f"Bearer {settings.llama_cloud_api_key}"}
    deadline = time.monotonic() + max_seconds
    while time.monotonic() < deadline:
        try:
            resp = client.get(url, params={"expand": "markdown_full"}, headers=headers)
        except Exception as exc:
            logger.warning("llamaparse: poll error for job %s — %s", job_id, exc)
            return {}
        if resp.status_code >= 400:
            logger.warning(
                "llamaparse: poll HTTP %d for job %s", resp.status_code, job_id
            )
            return {}
        payload = resp.json()
        status = (payload.get("job") or {}).get("status")
        if status == "COMPLETED":
            return payload
        if status in ("FAILED", "CANCELLED"):
            err = (payload.get("job") or {}).get("error_message", "")
            logger.warning("llamaparse: job %s %s — %s", job_id, status, err)
            return {}
        time.sleep(interval)
    logger.warning("llamaparse: polling timed out for job %s", job_id)
    return {}


def _llamaparse_call(url: str, tier: str) -> str:
    """Submit a parse job and return markdown, or "" on any failure path.

    Provider contract: never raises. The orchestrator catches via
    ``extract_pdf_markdown``'s for-loop logic.
    """
    if not settings.llama_cloud_api_key:
        return ""
    try:
        headers = {"Authorization": f"Bearer {settings.llama_cloud_api_key}"}
        with httpx.Client(timeout=_REQUEST_TIMEOUT_S) as client:
            resp = client.post(
                f"{settings.llama_cloud_base_url}/api/v2/parse",
                headers=headers,
                json={"source_url": url, "tier": tier, "version": "latest"},
            )
            if resp.status_code >= 400:
                logger.warning(
                    "llamaparse: submit HTTP %d for %s — %s",
                    resp.status_code,
                    url,
                    resp.text[:200],
                )
                return ""
            job_id = (resp.json() or {}).get("id")
            if not job_id:
                logger.warning("llamaparse: submit returned no job id for %s", url)
                return ""
            payload = _poll_job(
                client,
                job_id,
                max_seconds=_POLL_TIMEOUT_S,
                interval=_POLL_INTERVAL_S,
            )
            md = payload.get("markdown_full") or ""
            return md if isinstance(md, str) else ""
    except Exception as exc:
        logger.warning("llamaparse: error for %s — %s", url, exc)
        return ""


def _pymupdf4llm_call(url: str, tier: str) -> str:
    """Local pymupdf4llm fallback. Downloads bytes, renders to markdown.

    Ignores ``tier`` — only LlamaParse cares about tier. Never raises.
    """
    try:
        resp = httpx.get(url, follow_redirects=True, timeout=_REQUEST_TIMEOUT_S)
        if resp.status_code >= 400:
            logger.warning("pymupdf4llm: HTTP %d for %s", resp.status_code, url)
            return ""
        import pymupdf4llm

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
            tmp.write(resp.content)
            tmp.flush()
            md = pymupdf4llm.to_markdown(tmp.name)
        return md or ""
    except Exception as exc:
        logger.warning("pymupdf4llm: error for %s — %s", url, exc)
        return ""


# Provider names in priority order. The actual functions are resolved from
# module globals at call time so tests can `monkeypatch.setattr(pdf_extract,
# "_llamaparse_call", ...)` without rebuilding a tuple list.
_PROVIDER_NAMES: list[str] = ["llamaparse", "pymupdf4llm"]


def extract_pdf_markdown(url: str, *, tier: str = "cost_effective") -> tuple[str, str]:
    """Extract a PDF at ``url`` to markdown via the provider chain.

    Returns ``(markdown, provider_label)`` for the first non-empty provider.
    Raises ``ValueError`` if every provider returns empty.
    """
    fn_by_name: dict[str, Callable[[str, str], str]] = {
        "llamaparse": _llamaparse_call,
        "pymupdf4llm": _pymupdf4llm_call,
    }
    for name in _PROVIDER_NAMES:
        md = fn_by_name[name](url, tier)
        if md:
            logger.info(
                "pdf_extract: %s succeeded for %s (%d chars)", name, url, len(md)
            )
            return md, name
    raise ValueError("no provider produced markdown")
