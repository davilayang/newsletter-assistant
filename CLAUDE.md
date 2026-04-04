# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A personal knowledge assistant built in two phases:
- **Phase 1** — LiveKit voice agent that reads Gmail Medium newsletter emails each morning, summarises articles, answers questions, and takes notes
- **Phase 2** — Knowledge graph (separate repo: `knowledge-pipeline`) — Neo4j-based semantic search

## Git Workflow

Main branch is **protected**. All changes must go through feature branches and pull requests — never commit directly to main.

## Package Manager

This project uses [`uv`](https://docs.astral.sh/uv/) exclusively with **uv workspaces**. Do not use `pip` or `poetry`.

```bash
uv sync              # Install all workspace members + dev deps
uv run <command>     # Run a command in the project virtualenv
```

### Workspace Members

| Package | Path | Description |
|---|---|---|
| `newsletter-core` | `packages/core` | Shared primitives (config, Gmail client, notes) |
| `newsletter-knowledge` | `packages/knowledge` | Scraping, parsing, stores (SQLite, ChromaDB) |
| `newsletter-mcp` | `packages/mcp` | MCP servers (Gmail) |
| `newsletter-agent` | `services/agent` | LiveKit voice agent |
| `newsletter-frontend` | `services/frontend` | NiceGUI web UI |

## Common Commands (via `poe`)

```bash
uv run poe check      # Run all checks: fmt, lint, mypy, tests
uv run poe test       # Run tests (pytest -v)
uv run poe fmt-fix    # Auto-fix formatting with black
uv run poe lint-fix   # Auto-fix linting with ruff
uv run poe fix        # Auto-fix formatting + linting
uv run poe mypy       # Type-check with mypy
```

Run a single test file:
```bash
uv run pytest tests/path/to/test_foo.py -v
```

## Evaluation Tests

LLM evaluation tests verify the agent selects the correct tools with correct arguments. They call the LLM directly (no LiveKit session) and use [DeepEval](https://deepeval.com/) metrics.

```bash
uv run poe test-eval                              # Run all eval scenarios
uv run poe test-eval-one newsletter_name          # Run by name (substring match)
uv run poe test-eval-one stt                      # All STT scenarios
```

**Requires:** `.env.eval` with `EVAL_MODEL` and `EVAL_API_KEY` (see `.env.eval.example`).

Results auto-save to `results/eval_<model>_<timestamp>.json`. Compare models:
```bash
uv run python scripts/compare_eval.py results/model_a.json results/model_b.json [model_c.json ...]
```

### Scenario files

Scenarios are YAML-driven in `tests/agent/scenarios/`. Each file covers one behavioral dimension:

| File | Dimension | What it tests |
|------|-----------|---------------|
| `tool_selection.yaml` | Tool selection | Correct tool for user intent (newsletter, URL, recall, preference) |
| `stt_robustness.yaml` | STT robustness | Real Whisper misrecognitions still route correctly |
| `write_gate_safety.yaml` | Write-gate safety | Write tools only called on explicit user request |
| `workflow_adherence.yaml` | Workflow adherence | Agent follows prescribed conversational flow |
| `error_recovery.yaml` | Error recovery | Ambiguous input triggers clarification, not tools |

### Adding a new scenario

Add a YAML entry to the appropriate file — no Python code needed:

```yaml
- name: my_new_scenario
  dimension: tool_selection
  description: "What this scenario verifies"
  turns:
    - role: user
      content: "user input here"
  expected_tools: ["list_newsletters"]  # empty list = no tool call expected
  exact_match: true                     # true = exactly these tools, no others
  variations:                           # optional: alternative phrasings
    - "another way to say it"
    - "yet another phrasing"
```

For multi-turn scenarios, include assistant and tool turns as context before the final user message. See existing scenarios for examples.

## Entry Points (via `poe`)

```bash
uv run poe agent               # Run voice agent (console mode, loads .env)
uv run poe agent dev           # Run voice agent in dev mode
uv run poe frontend            # Run NiceGUI UI at http://127.0.0.1:8080 (loads .env)
```

## Datasette (DB Browser + JSON API)

Datasette serves `raw_store.db` and `sessions.db` via web UI and JSON API on port 8081.

```bash
# Local: start via Docker
docker compose --profile tools up datasette

# Remote: SSH tunnel to server's Datasette
uv run poe tunnel datasette
```

JSON API endpoints (once running at `http://localhost:8081`):
```
GET /-/databases.json                              # List databases
GET /sessions/-/tables.json                        # List tables in sessions db
GET /sessions/sessions.json?_size=5                # Query table (paginated)
GET /sessions.json?sql=SELECT+*+FROM+sessions+LIMIT+5  # Arbitrary SQL
```

Append `.json` to any page URL or add `?_format=json` for JSON output.

## Architecture

```
packages/
  core/src/core/          # Shared primitives — imported by all other packages
    config.py             # pydantic-settings (Settings), loads .env
    gmail/
      client.py           # OAuth 2.0 auth flow + Gmail service client
      ops.py              # list_messages, get_message_content, get_message_html_body, create_draft, send_draft
    notes.py              # Append-only markdown notes writer → data/notes/<date>_notes.md

  knowledge/src/knowledge/  # Scraping, parsing, stores
    parsers/              # Newsletter email parsers
      medium.py           # Medium Daily Digest HTML → list of Listing objects
      the_batch.py        # "The Batch" (DeepLearning.AI) HTML → markdown
      boring_cashcow.py   # "Boring Cash Cow" ConvertKit HTML → markdown
    fetcher/              # Tiered article fetcher
      orchestrator.py     # fetch_and_cache() — single entry point, tier routing
      jina.py             # Tier 1: Jina Reader (r.jina.ai)
      rapid_api.py        # Tier 2: mediumapi.com (Medium URLs only)
      tavily.py           # Tier 2: Tavily (non-Medium URLs)
      validator.py        # Content validation (is_valid_content)
    store.py              # SQLite: newsletters + contents tables
    session_store.py      # SQLite: voice session transcripts + user preferences
    vector_store.py       # ChromaDB: chunk → embed → upsert, semantic search (articles + conversations)
    graph.py              # Neo4j (Phase 2+)

  mcp/src/mcp/            # MCP servers — one sub-package per server
    gmail/
      server.py           # FastMCP: get_unread_emails, create_draft_reply, send_draft_message

services/
  agent/src/agent/        # LiveKit voice agent
    agent.py              # AgentServer: Groq STT → Ollama LLM (fallback: OpenAI) → Kokoro TTS (fallback: OpenAI)
    model_factory.py      # LLM/TTS fallback chain builders from config/models.yaml
    memory.py             # build_chat_context: injects timestamp, preferences, recent session summaries
    summarize.py          # Post-session summary generation (subprocess, writes to session_store + vector_store)
    newsletters.py        # Newsletter source registry (loads config/newsletters.yaml)
    speech.py             # TTS text normalization (loads config/speech_replacements.yaml)
    tools.py              # LLM function tools: list_newsletters, fetch_newsletter, fetch_listing_article, read_user_article, save_note, index_content, recall, set_preference
    tracing.py            # Langfuse tracing via LiveKit native OTel integration
    evaluators.py         # Code-based session evaluators (write-gate, markdown, response length)
    prompts/
      main_agent.j2       # Jinja2 system prompt template

  frontend/src/frontend/  # NiceGUI web UI (served on port 8080)
    app.py                # Entrypoint — ui.run()
    page.py               # Single-page layout: header, drawer (articles + search), voice session, transcript, notes
    routes.py             # FastAPI GET /token — issues LiveKit JWT and dispatches agent to room
    livekit_widget.py     # HTML/JS widget for LiveKit audio (WebSocket push to NiceGUI)

config/                   # Runtime config files (not gitignored)
  models.yaml             # LLM primary/fallback chain + TTS voice config
  newsletters.yaml        # Newsletter registry: name → Gmail query + type (listing_based | content_email)
  quick_replies.yaml      # UI quick-reply chip labels and messages
  speech_replacements.yaml  # TTS normalisation regex rules (markdown stripping, acronym expansion)

data/                     # Runtime — gitignored
  raw_store.db            # Medium articles SQLite store (back this up)
  the_batch.db            # The Batch newsletter SQLite store
  boring_cashcow.db       # Boring Cash Cow newsletter SQLite store
  sessions.db             # Voice session transcripts + user preferences
  notes/                  # Saved voice session notes (markdown per day)
  chroma/                 # ChromaDB vector index (rebuildable from raw_store.db)

creds/                    # GCP OAuth credentials — gitignored
  credentials.json        # Download from Google Cloud Console
  token.json              # Auto-generated on first run

docker/                   # Per-service Dockerfiles
  agent/Dockerfile
  frontend/Dockerfile
  datasette/Dockerfile    # Datasette web UI + JSON API for DB inspection

k8s/                      # Kubernetes deployment manifests (K3s)
  namespace.yaml
  pvc.yaml
  kustomization.yaml
  agent/deployment.yaml
  frontend/deployment.yaml, ingress.yaml, service.yaml
  cert-manager/cluster-issuer.yaml

scripts/                  # Deployment & utility scripts
  bootstrap-hcloud.sh     # Hetzner Cloud server provisioning
  bootstrap-k3s.sh        # K3s cluster setup
  deploy-hcloud.sh        # Deploy to Hetzner
  deploy-pi.sh            # Deploy to Raspberry Pi
  reembed.py              # Re-embed all content in ChromaDB
  headless_browser.py     # Headless browser scraping utility
  compare_eval.py         # Compare eval results across models (N-way, colored output)

tests/                    # Tests (stay at root)
  agent/
    scenarios/            # YAML eval scenarios (one file per dimension)
      tool_selection.yaml
      stt_robustness.yaml
      write_gate_safety.yaml
      workflow_adherence.yaml
      error_recovery.yaml
    test_scenarios.py     # DeepEval parametrized test runner (loads scenarios/*.yaml)
    test_helpers.py       # LLM-direct test harness (run_scenario, extract_tool_schemas)
    conftest.py           # Fixtures: system_prompt, all_tools
```

**Dependency rule:** `core/` is the only shared package. `mcp/`, `agent/`, `knowledge/` never import from each other. `frontend/` is the exception — it imports from `knowledge/` (raw_store, vector_store) for the UI sidebar.

**Voice agent stack** (configurable via `config/models.yaml`):
```
STT:  Groq Whisper (whisper-large-v3-turbo)
LLM:  Ollama qwen3.5:cloud (primary, 10s timeout) → OpenAI gpt-4.1-mini (fallback)
TTS:  Kokoro (local, http://localhost:3000/v1) → OpenAI gpt-4o-mini-tts (fallback)
```

**Article fetcher tiers** (`knowledge/fetcher/orchestrator.py`):
```
Medium URLs:  Jina Reader → mediumapi.com (RapidAPI)
Other URLs:   Jina Reader → Tavily
```
`fetch_and_cache(url)` is the single entry point — every successful fetch is persisted to `raw_store` automatically.

**Data:** Back up all `data/*.db` files. The ingestion pipeline lives in a separate repo (`knowledge-pipeline`).

## MCP Server Configuration

To register the Gmail MCP server in `.mcp.json` (for Claude Code CLI):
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

## Setup Prerequisites

1. GCP OAuth 2.0 credentials at `creds/credentials.json` (Google Cloud Console → Gmail API → Credentials → OAuth 2.0 Client IDs)
2. `.env` file at project root — required keys (see `packages/core/src/core/config.py`):
   - `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`
   - `GROQ_API_KEY` *(STT — Groq Whisper)*
   - `OPENAI_API_KEY` *(LLM/TTS fallback)*
   - `STORAGE_SECRET` *(signs NiceGUI browser session cookies — generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`)*
   - `RAPIDAPI_KEY` *(required for Tier 2 mediumapi.com fetcher)*
   - `OLLAMA_API_KEY` *(optional — if Ollama instance requires auth)*
   - `JINA_API_KEY` *(optional — higher rate limits)*
   - `TAVILY_API_KEY` *(optional — fallback fetcher for non-Medium URLs)*
   - `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` *(Phase 2+)*
3. `uv` installed
4. Ollama running with `qwen3.5:cloud` model pulled (primary LLM)
5. Kokoro TTS server running at `http://localhost:3000/v1` *(optional — falls back to OpenAI TTS)*
