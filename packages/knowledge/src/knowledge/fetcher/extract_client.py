"""HTTP client for kp's extraction endpoint — the single implementation of LLM
extraction across the personal-knowledge-OS.

Wire shape (see ``knowledge-pipeline/services/fetcher/src/fetcher/endpoints/extract.py``)::

    {
      "results": [{"task": str, "schema_version": int, "payload": {...}}],
      "errors":  [{"task": str, "code": str, "detail": str,
                   "retryable": bool, "blocked_by": str | None}],
      "calls":   [{"task", "prompt_label", "prompt_sha256", "provider", "model",
                   "tokens_in", "tokens_out", "cached_tokens", "duration_ms"}],
      "cache_hits": [str]
    }

A partial batch is a 200 with entries in ``errors``: inside a voice turn, a
narrative plus a named failure beats an exception.
"""

from dataclasses import dataclass, field
from typing import Any

import httpx

from core.config import settings

_EXTRACT_PATH = "/v1/extract"

# Backstop against a hung request, not a latency target.
_DEFAULT_TIMEOUT_S = 180.0

# One key per value `orchestrator.source_key_for_url` can return, `web` included
# even though it maps to the same `article` the fallback gives.
_CONTENT_TYPE_BY_SOURCE = {
    "youtube": "youtube",
    "arxiv": "arxiv",
    "medium": "medium",
    "pdf": "file_pdf",
    "podcast": "file_audio",
    "facebook": "facebook",
    "web": "article",
}


def content_type_for_source(src_key: str | None) -> str:
    """kp's content type for one of NA's source keys.

    kp does not validate the value, so a missing key is not an error — just
    every prompt quietly reading a transcript as prose.
    """
    return _CONTENT_TYPE_BY_SOURCE.get(src_key or "", "article")


@dataclass
class ExtractResult:
    """One ``/v1/extract`` response, indexed the way the agent consumes it."""

    payloads: dict[str, dict[str, Any]] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)
    cache_hits: list[str] = field(default_factory=list)


class ExtractionUnavailable(RuntimeError):
    """The request produced nothing — unreachable, timed out, or refused.
    Distinct from a task that ran and failed, which arrives in a 200."""


async def extract_via_service(
    client: httpx.AsyncClient,
    *,
    content: str,
    content_type: str,
    tasks: list[str],
    user_notes: str | None = None,
) -> ExtractResult:
    """Call ``POST /v1/extract`` on kp's fetcher service.

    Raises:
        ExtractionUnavailable: transport failure, timeout, or a non-200 reply.
    """
    body: dict[str, Any] = {
        "content": content,
        "content_type": content_type,
        "tasks": tasks,
    }
    if user_notes:
        body["user_notes"] = user_notes
    try:
        response = await client.post(
            _EXTRACT_PATH, json=body, timeout=_DEFAULT_TIMEOUT_S
        )
    except httpx.HTTPError as exc:
        raise ExtractionUnavailable(f"{type(exc).__name__}: {exc}") from exc

    if response.status_code != 200:
        try:
            problem = response.json()
        except ValueError:
            problem = {}
        # A gateway between NA and kp can answer with a bare JSON string or a
        # list; kp's own problem+json is always an object. Narrow here so the
        # error route cannot itself raise.
        if not isinstance(problem, dict):
            problem = {}
        title = problem.get("title") or f"HTTP {response.status_code}"
        raise ExtractionUnavailable(f"{title}: {problem.get('detail')}")

    # A 200 whose body does not match the wire shape above is still a reply that
    # produced nothing usable, so it leaves by the same door as a timeout. The
    # caller catches `ExtractionUnavailable` alone and falls back to speaking the
    # raw article; anything else escaping here aborts the voice turn instead and
    # loses content already fetched. Covers a non-JSON body kept at 200 by a
    # proxy (`ValueError`), a body that is not an object (`AttributeError`), and
    # a field kp renames on its side (`KeyError`).
    try:
        payload = response.json()
        return ExtractResult(
            payloads={r["task"]: r["payload"] for r in payload.get("results") or []},
            failures={
                e["task"]: f"{e.get('code', 'TASK_FAILED')}: {e.get('detail')}"
                for e in payload.get("errors") or []
            },
            calls=payload.get("calls") or [],
            cache_hits=payload.get("cache_hits") or [],
        )
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ExtractionUnavailable(
            f"unreadable 200 body: {type(exc).__name__}: {exc}"
        ) from exc


def make_client() -> httpx.AsyncClient:
    """An httpx client pointed at the configured fetcher service."""
    return httpx.AsyncClient(base_url=settings.fetcher_url, timeout=_DEFAULT_TIMEOUT_S)
