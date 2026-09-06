"""HTTP client for kp's extraction endpoint.

Wraps ``POST {settings.fetcher_url}/v1/extract``, the single implementation of
LLM extraction across the personal-knowledge-OS. It used to exist twice — here
and in knowledge-pipeline's Dagster assets — and the copies drifted on prompt
version, model, call shape and failure mode, with nothing recording which one
produced a given stored narrative.

Wire shape (see ``knowledge-pipeline/services/fetcher/src/fetcher/endpoints/extract.py``)::

    {
      "results": [{"task": str, "schema_version": int, "payload": {...}}],
      "errors":  [{"task": str, "code": str, "detail": str,
                   "retryable": bool, "blocked_by": str | None}],
      "calls":   [{"task", "prompt_label", "prompt_sha256", "provider", "model",
                   "tokens_in", "tokens_out", "cached_tokens", "duration_ms"}],
      "cache_hits": [str]
    }

A partial batch is a 200 with entries in ``errors``, which matters most here:
this runs inside a voice turn, where a narrative plus a named failure beats an
exception.

``calls`` is why the response carries more than payloads. The old in-process
path emitted a ``core_llm_calls`` row per call through ``core.llm``; an HTTP
request passes through none of it, so those rows are written from here or the
session-replay eval silently reads back nothing.
"""

from dataclasses import dataclass, field
from typing import Any

import httpx

from core.config import settings

_EXTRACT_PATH = "/v1/extract"

# Generous next to a fetch: several sequential model calls over a long article.
# A backstop against a hung request, not a latency target.
_DEFAULT_TIMEOUT_S = 180.0

# NA names sources for its own routing; kp's prompts branch on kp's taxonomy.
# Mapped rather than passed through: an unrecognised value silently takes the
# generic branch of every prompt, so a transcript would be read as an article
# with nothing reporting it.
#
# One key per value `orchestrator.source_key_for_url` can return, `web`
# included even though it maps to the same `article` the fallback would give —
# the guard above is only real if the commonest source reaches its answer by
# being listed rather than by missing.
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

    Falls back to ``article``, which the prompts treat as prose: right for an
    unknown web source, wrong for spoken audio — hence the explicit mappings.
    kp does not validate the value, so a key that goes missing here is not an
    error, just every prompt quietly reading a transcript as prose.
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
    refused. Distinct from a task that ran and failed, which arrives in a 200
    and leaves its siblings usable."""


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
