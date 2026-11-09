"""HTTP client for kp's searcher, `POST /v1/search`.

The request and response follow the hub search contract, version 2
(`documents/knowledge-os/contracts/search.md` in davilayang/data-context-builder).
A reply that cannot be used raises, so a caller never reads a failure as
"nothing found": `SearchBusy` for a 429 (too many MCP searches at once),
`SearchUnavailable` for everything else.
"""

from typing import Any

import httpx

from core.config import settings

CONTRACT_VERSION = 2
_SEARCH_PATH = "/v1/search"
# The searcher's own default deadline when a request sends none.
_DEFAULT_DEADLINE_MS = 5000
# Past the search's deadline, for the round trip and the response.
_TIMEOUT_MARGIN_S = 2.0


class SearchUnavailable(RuntimeError):
    """The search produced no usable answer: unreachable, timed out, an error
    status, or a body this client cannot read."""


class SearchBusy(SearchUnavailable):
    """The searcher refused the request because too many ran at once (429)."""


def search(
    query: str,
    *,
    caller: str,
    k: int | None = None,
    k_per_source: dict[str, int] | None = None,
    sources: list[str] | None = None,
    since: str | None = None,
    deadline_ms: int | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """One search; the parsed response. Omitted options are left out of the
    request, so the searcher's defaults apply.

    Raises:
        SearchBusy: a 429.
        SearchUnavailable: any other unusable reply.
    """
    body: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "query": query,
        "caller": caller,
    }
    for key, value in (
        ("k", k),
        ("k_per_source", k_per_source),
        ("sources", sources),
        ("since", since),
        ("deadline_ms", deadline_ms),
    ):
        if value is not None:
            body[key] = value
    timeout = (deadline_ms or _DEFAULT_DEADLINE_MS) / 1000 + _TIMEOUT_MARGIN_S
    http = client or httpx.Client(base_url=settings.searcher_url)
    try:
        response = http.post(_SEARCH_PATH, json=body, timeout=timeout)
    except httpx.HTTPError as exc:
        raise SearchUnavailable(f"{type(exc).__name__}: {exc}") from exc
    finally:
        if client is None:
            http.close()
    if response.status_code == 429:
        raise SearchBusy("search is busy")
    if response.status_code != 200:
        raise SearchUnavailable(f"HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise SearchUnavailable(f"200 with a non-JSON body: {exc}") from exc
    if (
        not isinstance(payload, dict)
        or payload.get("contract_version") != CONTRACT_VERSION
    ):
        raise SearchUnavailable("a response this client does not read")
    return payload
