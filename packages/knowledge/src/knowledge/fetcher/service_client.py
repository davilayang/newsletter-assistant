"""HTTP client for kp's standalone fetcher service.

Wraps ``POST {settings.fetcher_url}/v1/fetch`` with two surfaces:

- ``fetch_via_service`` — async, takes a caller-provided ``httpx.AsyncClient``.
- ``_fetch_via_service_sync`` — sync wrapper around a thread-local
  ``httpx.Client``. Used by orchestrator.fetch_and_cache (sync entry point).
  Implemented with a thread-local Client rather than ``asyncio.run()`` so
  concurrent callers don't pay the cost of building+tearing an event loop
  per fetch.

Wire shape from kp (see ``knowledge-pipeline/services/fetcher/src/fetcher/types.py``):

    {
      "markdown": str,
      "kind": str,                       # arxiv|youtube|medium|pdf|article
      "canonical_url": str,
      "tier_used": str,
      "fetched_at": str (ISO8601),
      "cache_hit": bool,
      "etag": str,
      "tier_log": list[dict],
      "metadata": dict                   # {title, author, content_date, ...}
    }

Mapped to NA's ``FetchResult``. ``metadata.title`` → ``title``,
``metadata.author`` → ``author``, ``metadata.content_date`` →
``content_date``, ``tier_used`` → ``fetch_tier``. ``etag`` and
``tier_log`` are dropped — NA's ``raw_store.contents`` has no columns
for them; a future staleness-guard PR will plumb them in lockstep with
the schema migration that needs them.

Failure mapping:

- ``httpx.ConnectError`` / ``httpx.ConnectTimeout`` → ``ServiceUnreachable``
- ``httpx.ReadTimeout`` / ``httpx.WriteTimeout`` → ``ServiceFetchFailed(retryable=True)``
- HTTP 4xx/5xx with ``problem+json`` body → ``ServiceFetchFailed`` carrying
  ``retryable`` from the body (server-authoritative).

Callers decide what to do on failure; the orchestrator does not retry
inside the sync wrapper.
"""

from __future__ import annotations

import threading

from datetime import date
from typing import Any

import httpx

from core.config import settings

from .data_models import FetchResult

_FETCH_PATH = "/v1/fetch"
_DEFAULT_TIMEOUT_S = 120.0


class ServiceUnreachable(RuntimeError):
    """Raised when the fetcher service cannot be reached at all.

    Covers ConnectError, ConnectTimeout, DNS failure. Distinguishes a
    plumbing problem (service down, kos-network misconfigured) from a
    per-URL fetch failure surfaced via ``ServiceFetchFailed``.
    """


class ServiceFetchFailed(RuntimeError):
    """Raised when the service returned a non-200 problem+json response.

    Attributes:
        status: HTTP status code (e.g. 502, 504, 422).
        retryable: Server-authoritative retry hint from the problem+json body.
            ``True`` for transient failures (UPSTREAM_FAILURE,
            UPSTREAM_TIMEOUT, RATE_LIMITED); ``False`` for permanent
            (UNSUPPORTED_KIND, BAD_URL).
        body: Decoded problem+json body when available (for logging).
    """

    def __init__(
        self, *, status: int, retryable: bool, body: dict | None = None
    ) -> None:
        self.status = status
        self.retryable = retryable
        self.body = body or {}
        detail = (body or {}).get("detail") or (body or {}).get("title") or ""
        super().__init__(f"fetcher service returned {status}: {detail!r}")


def _parse_content_date(raw: object) -> date | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _map_response(payload: dict[str, Any]) -> FetchResult:
    """Map kp's wire shape to NA's `FetchResult`.

    `etag` and `tier_log` from the payload are intentionally dropped:
    NA's `raw_store.contents` has no columns for them. A future
    staleness-guard PR will re-add the fields in lockstep with a schema
    migration and the actual cache-invalidation logic.
    """
    metadata = payload.get("metadata") or {}
    return FetchResult(
        content=payload.get("markdown") or "",
        title=str(metadata.get("title") or ""),
        author=str(metadata.get("author") or ""),
        content_date=_parse_content_date(metadata.get("content_date")),
        fetch_tier=str(payload.get("tier_used") or ""),
    )


def _build_request_body(url: str, *, allow_paid: bool) -> dict[str, Any]:
    return {"url": url, "allow_paid": allow_paid, "quality": "fast"}


async def fetch_via_service(
    client: httpx.AsyncClient,
    *,
    url: str,
    kind: str | None = None,
    allow_paid: bool = True,
) -> FetchResult:
    """Call ``POST /v1/fetch`` on kp's fetcher service.

    ``kind`` is ignored by the service today (handler routing happens
    server-side) but kept in the signature so NA's dispatch knows what it
    intends to fetch — useful for tracing/metrics later. ``allow_paid``
    defaults True because NA's existing tier order already exercises paid
    fallbacks (RapidAPI for Medium, LlamaParse for arXiv).

    Raises:
        ServiceUnreachable: transport-layer failure (ConnectError, DNS).
        ServiceFetchFailed: HTTP non-200 with problem+json body.
    """
    body = _build_request_body(url, allow_paid=allow_paid)
    try:
        resp = await client.post(_FETCH_PATH, json=body, timeout=_DEFAULT_TIMEOUT_S)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise ServiceUnreachable(str(exc)) from exc
    except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout) as exc:
        raise ServiceFetchFailed(
            status=504, retryable=True, body={"detail": str(exc)}
        ) from exc

    if resp.status_code == 200:
        return _map_response(resp.json())

    try:
        problem = resp.json()
    except ValueError:
        problem = {}
    raise ServiceFetchFailed(
        status=resp.status_code,
        retryable=bool(problem.get("retryable", False)),
        body=problem,
    )


# ---------------------------------------------------------------------------
# Sync wrapper — thread-local httpx.Client
# ---------------------------------------------------------------------------
#
# NA's orchestrator (`fetch_and_cache`) is sync today. Callers wrap it in
# `loop.run_in_executor(...)` from the LiveKit agent. The async client above
# is the right shape for an eventual async migration; for now we expose a
# sync entry point that reuses a thread-local httpx.Client so concurrent
# fetcher dispatches don't each pay connection-pool setup cost.
#
# `asyncio.run()` would also work but creates+tears the event loop per call,
# stalling under parallel load — measured ~10× slower than a thread-local
# Client in pre-merge benchmarking.

_thread_local = threading.local()


def _get_sync_client() -> httpx.Client:
    client = getattr(_thread_local, "client", None)
    if client is None:
        client = httpx.Client(base_url=settings.fetcher_url, timeout=_DEFAULT_TIMEOUT_S)
        _thread_local.client = client
    return client


def _reset_thread_local_client_for_tests() -> None:
    """Clear the thread-local Client so tests can swap httpx.Client out."""
    client = getattr(_thread_local, "client", None)
    if client is not None:
        try:
            client.close()
        except Exception:
            pass
    _thread_local.client = None


def _fetch_via_service_sync(
    *, url: str, kind: str | None = None, allow_paid: bool = True
) -> FetchResult:
    """Sync entrypoint into the fetcher service. See ``fetch_via_service``."""
    client = _get_sync_client()
    body = _build_request_body(url, allow_paid=allow_paid)
    try:
        resp = client.post(_FETCH_PATH, json=body)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise ServiceUnreachable(str(exc)) from exc
    except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout) as exc:
        raise ServiceFetchFailed(
            status=504, retryable=True, body={"detail": str(exc)}
        ) from exc

    if resp.status_code == 200:
        return _map_response(resp.json())

    try:
        problem = resp.json()
    except ValueError:
        problem = {}
    raise ServiceFetchFailed(
        status=resp.status_code,
        retryable=bool(problem.get("retryable", False)),
        body=problem,
    )
