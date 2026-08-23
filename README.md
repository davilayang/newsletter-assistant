# Email Newsletter Assistant

A personal knowledge assistant built on Gmail and LiveKit. Talk to your newsletters by voice — ask questions, get summaries, take notes. Article content is stored in SQLite and ChromaDB for semantic search.

## Project Structure

```
packages/
  core/              # Shared: Gmail client, config (pydantic-settings), notes writer
  knowledge/         # Newsletter parsers, article fetcher, SQLite + ChromaDB stores
  mcp/               # MCP servers (Gmail)
services/
  agent/             # LiveKit voice agent + LLM function tools
  frontend/          # NiceGUI web UI (voice session, article sidebar, transcript)
config/              # Subscription registry (subscriptions.yaml), TTS rules
scripts/             # Deployment and setup scripts
docker/              # Per-service Dockerfiles
data/                # Runtime data — gitignored (corpus.db, the_batch.db, chroma/)
creds/               # OAuth credentials — gitignored
```

## Development Instructions

**Prerequisites**

1. **Python 3.13** and [`uv`](https://docs.astral.sh/uv/)
2. **GCP OAuth 2.0 credentials** for Gmail API
   - Google Cloud Console → Gmail API → Credentials → OAuth 2.0 Client IDs → Download JSON
   - Save as `creds/credentials.json`
3. **API keys and secrets** — create a `.env` file from `.env.example` at the project root
   - [LiveKit](https://cloud.livekit.io/) — voice agent transport
   - [OpenAI](https://platform.openai.com/) — agent LLM (via LiveKit plugin)
   - [RapidAPI](https://rapidapi.com/) — article fetcher (mediumapi.com, Tier 2)
   - `STORAGE_SECRET` — signs NiceGUI browser session cookies. Generate with: `python -c "import secrets; print(secrets.token_urlsafe(32))"`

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

The agent exposes LLM function tools for reading newsletters, fetching articles, saving notes, and searching the knowledge base. See [`services/agent/src/agent/tools/`](services/agent/src/agent/tools/) for the full list — one module per domain (`content`, `subscriptions`, `knowledge`, `profile`, `coaching`).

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

### Data Files

Gitignored — back up `data/*.db`:
- `data/corpus.db` — Article content (source of truth)
- `data/the_batch.db` — The Batch newsletter sections
- `data/boring_cashcow.db` — Boring Cash Cow newsletter sections
- `data/sessions.db` — Voice session transcripts and user preferences
- `data/chroma/` — ChromaDB vector index (rebuildable from corpus.db)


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

### SQLite Database Browser

Browse the SQLite databases via [Datasette](https://datasette.io/) — provides a web UI, SQL editor, and JSON API. Runs under the `tools` profile so it won't start with the main services.

```bash
# Start Datasette (along with Dozzle, Caddy)
docker compose --profile tools up
```

Datasette is reachable directly at `http://localhost:8081/databases/` (or via Caddy at `http://localhost:8083/databases/`). Append `.json` to any page URL for the JSON API.

Remote (Tailscale): `https://<vm-tailnet-host>/databases/`.

Remote (SSH-tunnel fallback):

```bash
uv run poe tunnel datasette    # forwards localhost:8081 → Datasette on the VM
# then open http://localhost:8081/databases/
```

## Others

### Kubernetes

For k8s deployment on Hetzner Cloud, see [k8s/README.md](k8s/README.md).

### Newsletter Assistant MCP Server

Exposes the corpus to Claude: 5 resource types (`corpus://stats`, `article://{source}/{content_id}`, `vector://neighbors/{article_id}`, `session://transcript/{session_id}`, `note://daily/{date}`, `extract://{schema}/{article_id}`), the `search_knowledge` tool, and the `/deep_dive` and `/extract_session_todos` prompts.

Register in `.mcp.json`:

```json
{
  "mcpServers": {
    "newsletter-assistant": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/newsletter-assistant", "run", "python", "-m", "mcp_server.app"]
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
