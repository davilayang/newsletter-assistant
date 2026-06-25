FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

WORKDIR /app

# livekit-rtc requires libgobject-2.0 (glib) for its native FFI library
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
  && rm -rf /var/lib/apt/lists/*

# Install dependencies — this layer is cached until pyproject.toml / uv.lock change.
# Copy workspace manifests needed to resolve newsletter-agent.
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/pyproject.toml
COPY packages/knowledge/pyproject.toml packages/knowledge/pyproject.toml
COPY packages/eval/pyproject.toml packages/eval/pyproject.toml
COPY services/agent/pyproject.toml services/agent/pyproject.toml
RUN uv sync --frozen --no-dev --no-install-workspace --package newsletter-agent

ENV PATH="/app/.venv/bin:$PATH"

COPY packages/core/src/ packages/core/src/
COPY packages/knowledge/src/ packages/knowledge/src/
COPY packages/eval/src/ packages/eval/src/
COPY services/agent/src/ services/agent/src/
COPY config/ ./config/

# Install workspace packages (editable) after source is copied
RUN uv sync --frozen --no-dev --package newsletter-agent

# Run as non-root (uid 1000 matches frontend's appuser + the host deploy user),
# so files written to the shared ./data volume aren't root-owned. The `-m` gives
# HOME=/home/appuser; the model-cache volume mounts at /home/appuser/.cache, so
# HF resolves the turn-detector cache from $HOME with no HF_HOME needed. mkdir +
# chown seeds ownership so a fresh named volume is appuser-writable (mirrors
# frontend's /app/.nicegui pattern).
RUN useradd -r -u 1000 -m appuser \
 && mkdir -p /home/appuser/.cache \
 && chown -R appuser /home/appuser/.cache
USER appuser

# NOTE: The LiveKit turn-detector model (~400MB) is downloaded at DEPLOY time,
# not here, because docker-compose mounts a named `model-cache` volume at
# /home/appuser/.cache which shadows any HF-cache content baked into the image.
# The deploy script runs `docker compose run --rm --no-deps agent agent.agent
# download-files` after `build`, which populates the volume idempotently.

ENTRYPOINT [".venv/bin/python", "-m"]
CMD ["agent.agent", "start"]
