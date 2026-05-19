FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

WORKDIR /app

# livekit-rtc requires libgobject-2.0 (glib) for its native FFI library
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    ffmpeg \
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

# Pre-download LiveKit turn-detector model + tokenizer (~400MB) so the first
# session doesn't pay the HF download cost. MultilingualModel.__init__ requires
# languages.json present locally (local_files_only=True), so without this the
# first session would crash on plugin instantiation.
#
# Invoked standalone (not via `agent.agent download-files`) because importing
# agent.agent fires get_gmail_service() at module load — creds aren't present
# in the build context. Importing the plugin module is enough to register it
# (Plugin.register_plugin(...) runs at import time).
RUN .venv/bin/python -c "from livekit.agents import Plugin; import livekit.plugins.turn_detector.multilingual; [p.download_files() for p in Plugin.registered_plugins]"

ENTRYPOINT [".venv/bin/python", "-m"]
CMD ["agent.agent", "start"]
