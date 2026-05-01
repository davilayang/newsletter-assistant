"""HTTP transport smoke tests for mcp_server.app."""

from mcp_server import app as mcp_app
from starlette.testclient import TestClient


def test_streamable_http_health_endpoint():
    """GET /health returns 200 and {status: ok}, no auth needed."""
    starlette_app = mcp_app._add_health_route(mcp_app.mcp.streamable_http_app())
    client = TestClient(starlette_app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_sse_health_endpoint():
    """GET /health on the SSE app variant also works."""
    starlette_app = mcp_app._add_health_route(mcp_app.mcp.sse_app())
    client = TestClient(starlette_app)
    resp = client.get("/health")
    assert resp.status_code == 200


def test_mcp_endpoint_reachable_without_auth():
    """The /mcp endpoint is reachable in-process (no Tailscale needed for tests).

    Tailscale handles auth at the network layer in production; the app itself
    has no auth middleware. This test confirms the endpoint is mounted.

    The streamable-http session manager requires lifespan startup to initialize
    its task group, so we use TestClient as a context manager.
    """
    starlette_app = mcp_app._add_health_route(mcp_app.mcp.streamable_http_app())
    with TestClient(starlette_app) as client:
        # MCP endpoint expects POST with JSON-RPC body; a bare GET should not 404.
        # We're only checking it's mounted (any non-404 status is fine).
        resp = client.get("/mcp")
        assert (
            resp.status_code != 404
        ), f"/mcp not mounted: {resp.status_code} {resp.text}"
