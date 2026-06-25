FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

WORKDIR /app

# Workspace manifests (cached layer — invalidated only on dep changes).
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/pyproject.toml
COPY packages/knowledge/pyproject.toml packages/knowledge/pyproject.toml
COPY packages/eval/pyproject.toml packages/eval/pyproject.toml
COPY packages/mcp/pyproject.toml packages/mcp/pyproject.toml
COPY services/agent/pyproject.toml services/agent/pyproject.toml
RUN uv sync --frozen --no-dev --no-install-workspace --package newsletter-mcp

ENV PATH="/app/.venv/bin:$PATH"

# Workspace source — copied after deps so source edits don't bust the dep cache.
COPY packages/core/src/ packages/core/src/
COPY packages/knowledge/src/ packages/knowledge/src/
COPY packages/eval/src/ packages/eval/src/
COPY packages/mcp/src/ packages/mcp/src/
COPY services/agent/src/ services/agent/src/
COPY config/ ./config/

# Final install with workspace packages in editable mode.
RUN uv sync --frozen --no-dev --package newsletter-mcp

# Bind to all interfaces inside the container so the Caddy sidecar can reach
# this service via the docker compose network (mcp_server:8082). There is no
# host port mapping in production — Caddy is the only way in, and Caddy is
# fronted by Tailscale Serve. Defaults to 127.0.0.1 in code (for local dev
# outside docker).
ENV MCP_HOST=0.0.0.0
ENV MCP_PORT=8082
EXPOSE 8082

# Run as non-root (uid 1000 matches frontend's appuser + the host deploy user),
# so brief/note writes (update_brief_status, update_note_content) to the shared
# ./data volume aren't root-owned.
RUN useradd -r -u 1000 -m appuser
USER appuser

ENTRYPOINT [".venv/bin/python", "-m"]
CMD ["mcp_server.app"]
