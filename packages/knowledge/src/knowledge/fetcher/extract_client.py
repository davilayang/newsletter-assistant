"""HTTP client for kp's extraction endpoint.

Wraps ``POST {settings.fetcher_url}/v1/extract``, the single implementation of
LLM extraction across the personal-knowledge-OS. It used to exist twice — here,
inside a LiveKit tool, and in knowledge-pipeline's Dagster assets — and the two
copies drifted on prompt version, model, call shape and failure mode. Whichever
was better, nobody could say which one produced a given stored narrative.

Wire shape (see ``knowledge-pipeline/services/fetcher/src/fetcher/endpoints/extract.py``)::

    {
      "results": [{"task": str, "schema_version": int, "payload": {...}}],
      "errors":  [{"task": str, "code": str, "detail": str,
                   "retryable": bool, "blocked_by": str | None}],
      "calls":   [{"task", "prompt_label", "prompt_sha256", "provider", "model",
                   "tokens_in", "tokens_out", "cached_tokens", "duration_ms"}],
      "cache_hits": [str]
    }

A partial batch is a 200 with entries in ``errors``. That matters here more than
anywhere else: this runs inside a voice turn, and a narrative plus a named
failure is worth far more to a waiting user than an exception.

``calls`` is why the response carries more than payloads. The old in-process path
emitted a ``core_llm_calls`` row per call through ``core.llm``; an HTTP request
passes through none of that, so the rows have to be written from here or the
session-replay eval silently reads back nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from core.config import settings

_EXTRACT_PATH = "/v1/extract"

# Generous next to a fetch: four sequential model calls over a long article. The
# voice agent is already inside a tool call here, so the ceiling is a backstop
# against a hung request, not a latency target.
_DEFAULT_TIMEOUT_S = 180.0

# NA names its sources for its own routing; kp's prompts branch on its taxonomy.
# Mapped rather than passed through, because an unrecognised value silently gets
# the generic branch of every prompt — a transcript would be read as an article
# and nothing would report that it had been.
_CONTENT_TYPE_BY_SOURCE = {
    "youtube": "youtube",
    "arxiv": "arxiv",
    "medium": "medium",
    "pdf": "file_pdf",
    "podcast": "file_audio",
    "article": "article",
    "github": "github",
    "facebook": "facebook",
}


def content_type_for_source(src_key: str | None) -> str:
    """kp's content type for one of NA's source keys.

    Falls back to ``article``, which is what the prompts treat as prose — the
    right default for an unknown web source and the wrong one for spoken audio,
    which is why the spoken sources are mapped explicitly above.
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
    """The request produced no results at all — unreachable, timed out, or
    refused. Distinct from a task that ran and failed, which arrives inside a
    200 and leaves its siblings usable."""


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
        title = problem.get("title") or f"HTTP {response.status_code}"
        raise ExtractionUnavailable(f"{title}: {problem.get('detail')}")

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


def make_client() -> httpx.AsyncClient:
    """An httpx client pointed at the configured fetcher service."""
    return httpx.AsyncClient(base_url=settings.fetcher_url, timeout=_DEFAULT_TIMEOUT_S)
