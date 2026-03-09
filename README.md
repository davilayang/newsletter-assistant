# Email Newsletter Assistant

A personal knowledge assistant built on Gmail and LiveKit. Talk to your newsletters by voice — ask questions, get summaries, take notes. A daily scraping pipeline accumulates article content into SQLite and ChromaDB for semantic search.

## Project Structure

```
packages/
  core/              # Shared: Gmail client, config (pydantic-settings), notes writer
  knowledge/         # Scraping pipeline, newsletter parsers, SQLite + ChromaDB stores
  mcp/               # MCP servers (Gmail)
services/
  agent/             # LiveKit voice agent + LLM function tools
  frontend/          # NiceGUI web UI (voice session, article sidebar, transcript)
  pipeline/          # Thin wrapper for pipeline CLI
config/              # Newsletter registry (newsletters.yaml), TTS rules
scripts/             # Deployment and setup scripts
docker/              # Per-service Dockerfiles
data/                # Runtime data — gitignored (medium.db, the_batch.db, chroma/)
creds/               # OAuth credentials — gitignored
```

## Development Instructions

**Prerequisites**

1. **Python 3.13** and [`uv`](https://docs.astral.sh/uv/)
2. **GCP OAuth 2.0 credentials** for Gmail API
   - Google Cloud Console → Gmail API → Credentials → OAuth 2.0 Client IDs → Download JSON
   - Save as `creds/credentials.json`
3. **API keys** — create a `.env` file from `.env.example` at the project root
   - [LiveKit](https://cloud.livekit.io/) — voice agent transport
   - [OpenAI](https://platform.openai.com/) — agent LLM (via LiveKit plugin)
   - [RapidAPI](https://rapidapi.com/) — article fetcher (mediumapi.com, Tier 2)
4. **Medium session** (optional) — run `uv run python scripts/medium_login.py` to save browser credentials for full article content. Auth state is saved to `creds/medium_auth.json`. Re-run when sessions expire (typically weeks to months).

```bash
uv sync

uv run poe check       # Run all checks: fmt, lint, mypy, tests
uv run poe test        # Run tests (pytest -v)
uv run poe fix         # Auto-fix formatting (black) + linting (ruff)
uv run poe mypy        # Type-check with mypy
uv run pytest tests/path/to/test_file.py -v   # Single test file
```

On first run the Gmail OAuth consent flow will open in your browser and save a token to `creds/token.json`.

### Voice Agent

Runs locally via `uv` — no Docker required. The agent connects to LiveKit for voice I/O (STT → LLM → TTS).

**Console mode** — text I/O in the terminal, no LiveKit room needed:

```bash
uv run poe agent
```
**Dev mode** — connects to a LiveKit room with hot reload:

```bash
uv run poe agent dev

# If using iTerm2, suppress the conflicting TERM_PROGRAM variable:
TERM_PROGRAM=0 uv run poe agent dev
```

Then open https://agents-playground.livekit.io/ and connect with your LiveKit credentials. Also see ["explicit dispatch"](https://docs.livekit.io/agents/server/agent-dispatch/#explicit) to configure the playground.

The agent exposes LLM function tools for reading newsletters, fetching articles, saving notes, and searching the knowledge base. See [`services/agent/src/agent/tools.py`](services/agent/src/agent/tools.py) for the full list.

### Voice Agent with Web UI

Starts both the UI frontend and the voice agent. The frontend serves the UI and dispatches the agent to a LiveKit room when a user connects.

```bash
# Via Docker Compose
docker compose up agent frontend 

# Or via uv
uv run poe agent
uv run poe frontend
```

Opens at `http://127.0.0.1:8080`. The UI provides a voice session widget, article sidebar, and transcript view.

**Mobile testing on local network:**

```bash
# Bind to all interfaces so the UI is reachable from other devices
APP_HOST=0.0.0.0 uv run poe frontend
```

Then find your machine's local IP (`ipconfig getifaddr en0` on macOS) and open `https://<your-ip>:8080` on your phone. Both devices must be on the same Wi-Fi network.

Microphone access requires HTTPS on mobile browsers. Generate local certs and configure in `.env`:

```bash
# Generate certs (requires mkcert: brew install mkcert)
mkcert -install
mkcert -cert-file certs/local.pem -key-file certs/local-key.pem localhost <your-ip>
```

```env
# .env
SSL_CERTFILE=certs/local.pem
SSL_KEYFILE=certs/local-key.pem
```

Install the mkcert root CA on your phone (`mkcert -CAROOT` → transfer `rootCA.pem`):
- **Android**: Settings → Security → Install from storage
- **iOS**: Settings → Profile Downloaded → Install → Certificate Trust Settings → enable

### (WIP) Scraping Pipeline

```bash
uv run poe pipeline
```

Reads unread newsletter emails from Gmail, fetches full article content, and stores everything in SQLite + ChromaDB. Idempotent — safe to run multiple times. Run daily via cron or Airflow.

**Data files** (gitignored — back up `data/*.db`):
- `data/medium.db` — Medium articles (source of truth)
- `data/the_batch.db` — The Batch newsletter sections
- `data/boring_cashcow.db` — Boring Cash Cow newsletter sections
- `data/chroma/` — ChromaDB vector index (rebuildable from medium.db)

## Deployment (Raspberry Pi) using HTTPS

Deploy the frontend and agent to a local Raspberry Pi via Docker.

**Prerequisites:** 

- Raspberry Pi configured with SSH access
- Docker Engine + Compose plugin on the Pi

### Initial Setup

```bash
chmod +x scripts/deploy-pi.sh scripts/generate-local-ca-cert.sh

# Add CA Certificates for HTTPS
# Required for microphone access on mobile browsers
./scripts/generate-local-ca-cert.sh

# Setup the project directory and sync config/creds files
./scripts/deploy-pi.sh setup
```

Then add/edit `.env`:

- Uncomment `SSL_CERTFILE` and `SSL_KEYFILE` 
- Set `APP_HOST=0.0.0.0`, `AGENT_MODE=start`, and all required API keys.

To trust on mobile devices, install the mkcert root CA (`mkcert -CAROOT` → transfer `rootCA.pem`):

- **Android**: Settings → Security → Install from storage
- **iOS**: Settings → Profile Downloaded → Install → Certificate Trust Settings → enable

### Updates

```bash
./scripts/deploy-pi.sh deploy               # build, transfer images, sync config, restart
./scripts/deploy-pi.sh deploy --no-images   # config-only update (skip image build/transfer)
```

Images are transferred via HTTP to avoid SSH encryption overhead on the Pi's CPU.

## Others

### Kubernetes

For k8s deployment on Hetzner Cloud, see [k8s/README.md](k8s/README.md).

### Gmail MCP Server

Exposes three tools to Claude: `get_unread_emails`, `create_draft_reply`, `send_draft_message`.

Register in `.mcp.json`:

```json
{
  "mcpServers": {
    "mcp-gmail": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/newsletter-assistant", "run", "-m", "mcp.gmail.server"]
    }
  }
}
```

Verify with `claude mcp list`.

### References

- https://github.com/livekit-examples/python-agents-examples
- https://github.com/livekit-examples/agent-starter-python
- https://github.com/livekit/python-sdks
- https://modelcontextprotocol.io/docs/develop/connect-local-servers
- https://support.google.com/mail/answer/7190
