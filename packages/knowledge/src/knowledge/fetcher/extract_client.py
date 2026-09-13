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

    try:
        payload = response.json()
    except ValueError as exc:
        raise ExtractionUnavailable(f"200 with a non-JSON body: {exc}") from exc
    return _parse_envelope(payload)


def _malformed(what: str) -> ExtractionUnavailable:
    """A 200 that does not carry the documented envelope.

    It leaves by the same door as a timeout because the caller treats that door
    as "extraction produced nothing usable" and falls back to speaking the raw
    article. Anything else escaping aborts a live voice turn instead, losing
    content already fetched.
    """
    return ExtractionUnavailable(f"malformed /v1/extract envelope: {what}")


def _entries(payload: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """One list-of-objects field of the envelope, or a refusal naming it.

    Checked rather than coerced: a wrong type here parses cleanly and surfaces
    a layer or two later — a scalar `calls` reaches the telemetry writer's
    `for call in ...`, past every fallback — so the boundary that knows the
    shape is the only place the error is still attributable.
    """
    value = payload.get(key) or []
    if not isinstance(value, list):
        raise _malformed(f"`{key}` is a {type(value).__name__}, expected a list")
    for entry in value:
        if not isinstance(entry, dict):
            raise _malformed(
                f"`{key}` holds a {type(entry).__name__}, expected objects"
            )
    return value


def _parse_envelope(payload: Any) -> ExtractResult:
    """The documented envelope, indexed the way the agent consumes it.

    Every check is one named wire condition, so a defect in this repo's own code
    still raises loudly instead of being read as a bad reply from kp.
    """
    if not isinstance(payload, dict):
        raise _malformed(f"body is a {type(payload).__name__}, expected an object")

    payloads: dict[str, dict[str, Any]] = {}
    for result in _entries(payload, "results"):
        if "task" not in result or "payload" not in result:
            raise _malformed(
                f"a `results` entry has keys {sorted(result)}, expected `task` "
                f"and `payload`"
            )
        payloads[result["task"]] = result["payload"]

    failures: dict[str, str] = {}
    for error in _entries(payload, "errors"):
        if "task" not in error:
            raise _malformed(f"an `errors` entry has keys {sorted(error)}, no `task`")
        failures[
            error["task"]
        ] = f"{error.get('code', 'TASK_FAILED')}: {error.get('detail')}"

    cache_hits = payload.get("cache_hits") or []
    if not isinstance(cache_hits, list) or not all(
        isinstance(name, str) for name in cache_hits
    ):
        raise _malformed("`cache_hits` is not a list of task names")

    return ExtractResult(
        payloads=payloads,
        failures=failures,
        calls=_entries(payload, "calls"),
        cache_hits=cache_hits,
    )


def make_client() -> httpx.AsyncClient:
    """An httpx client pointed at the configured fetcher service."""
    return httpx.AsyncClient(base_url=settings.fetcher_url, timeout=_DEFAULT_TIMEOUT_S)
