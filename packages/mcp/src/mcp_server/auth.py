"""Bearer-token middleware for HTTP-mode MCP transports.

The MCP spec assumes OAuth 2.0 for HTTP transports; some clients (e.g.
Claude Code) hard-fail on missing OAuth discovery endpoints unless the
request already carries an ``Authorization`` header. A static bearer
satisfies the client and adds defense-in-depth on top of network-level
auth (e.g. Tailscale).

Activated by setting ``MCP_BEARER_TOKEN`` in the environment.

Why middleware (not a FastAPI ``Depends`` dependency): we don't own the
``/mcp`` route — FastMCP does, inside an ASGI sub-app. FastAPI's
per-route ``Depends(security)`` pattern only fires for routes FastAPI
itself handled, so it can't gate a mounted sub-app. ``BaseHTTPMiddleware``
is the correct primitive for cross-cutting auth on a non-owned app.

We do reuse FastAPI's ``HTTPBearer`` security class for header parsing —
that part is framework-agnostic and gives us the OpenAPI-spec parsing
behaviour for free.
"""

from __future__ import annotations

import logging
import os

from fastapi.security import HTTPBearer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp

ENV_VAR = "MCP_BEARER_TOKEN"
_UNAUTH_PATHS = frozenset({"/health"})

log = logging.getLogger(__name__)

# auto_error=False so we can return our own 401/403 with custom bodies
# instead of FastAPI's default 403 "Not authenticated" response.
_bearer_parser = HTTPBearer(auto_error=False)


class BearerTokenMiddleware(BaseHTTPMiddleware):
    """Reject requests without a matching ``Authorization: Bearer <token>``.

    ``/health`` bypasses auth so liveness probes work without the token.
    """

    def __init__(self, app: ASGIApp, *, expected_token: str) -> None:
        super().__init__(app)
        if not expected_token:
            raise ValueError("BearerTokenMiddleware requires a non-empty token")
        self._expected = expected_token

    async def dispatch(self, request: Request, call_next):
        if request.url.path in _UNAUTH_PATHS:
            return await call_next(request)
        creds = await _bearer_parser(request)
        if creds is None:
            return JSONResponse({"error": "missing bearer token"}, status_code=401)
        if creds.credentials != self._expected:
            return JSONResponse({"error": "invalid bearer token"}, status_code=403)
        return await call_next(request)


def maybe_apply(app):
    """Wrap ``app`` with bearer-token auth if MCP_BEARER_TOKEN is set.

    No-op when the env var is empty/unset — caller logs a warning.
    Returns the (possibly-wrapped) app.
    """
    token = os.environ.get(ENV_VAR, "").strip()
    if not token:
        return app
    app.add_middleware(BearerTokenMiddleware, expected_token=token)
    return app
