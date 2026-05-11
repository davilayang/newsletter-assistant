# OpenWolf

@.wolf/OPENWOLF.md

This project uses OpenWolf for context management. Read and follow .wolf/OPENWOLF.md every session. Check .wolf/cerebrum.md before generating code. Check .wolf/anatomy.md before reading files.

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**A personal knowledge OS — voice-first, designed so everything you consume
either becomes something you built or something you'll still know precisely
months later.**

This project (`newsletter-assistant`) is the real-time agent layer. Its sibling
project ([`../knowledge-pipeline`](../knowledge-pipeline)) is the async
ingestion layer — owns entity-wiki synthesis from raw articles, RAG evaluation,
and vector store maintenance. Together they form one system: consumption +
thinking + retention + retrieval, with optional detour into applied work via
the research panel (Claude/Gemini CLI with codebase access).

The user is a single builder who learns by doing, consumes a lot of high-signal
content (newsletters, podcasts, YouTube talks, occasional research papers),
and wants their reading life to compound into projects shipped or knowledge
that stays.

## How compounding happens — two exit ramps

Every piece of consumed content should land in one of two durable forms (or both):

**Ramp 1 — Apply (hands-on topics).** Read a coding pattern, an architecture
writeup, a new tool — open the research panel, point Claude/Gemini at the
relevant codebase (`data/codebases/`), try the idea immediately. The artifact
is code shipped or experiment run. Best for content where "doing" is available
right now.

**Ramp 2 — Retain (pure-interest or future-relevance topics).** Read an RNA
biology paper, a podcast on cultural trends, a research talk on something
tangential — the artifact is a structured note, an entity wiki page that
updates over time (via knowledge-pipeline), or a precise-enough memory that
can be recalled with vector + entity-graph search months later.

**The thinking-partner layer (in progress) is the front door over both ramps.**
Today: voice + dialogue delivers summary and answers follow-up questions about
fetched content. Direction: probing the user's understanding, connecting new
content to prior reading, surfacing tensions worth noticing, pushing back on
weak arguments. The richer the engagement gets over time, the better the ramp
output.

What the agent surfaces *now* during dialogue becomes what the user can apply
or recall *later*. Abstractions evaporate; named people, attributed quotes,
specific numbers, and concrete examples persist.

## Where we are on the journey

This framing describes the destination. Reality today:

- **Working today:** Voice-first fetch + summary delivery + follow-up Q&A
  within the fetched content. Sub-agent extraction shipped at v0.20.5 with
  rich structured output. Notes capture works.
- **Aspirational — the "thinking partner" depth:** Today the agent reads
  and answers questions; it doesn't yet probe the user's understanding,
  connect new content to prior reading, surface tensions worth noticing,
  or push back on weak arguments. The upgrade from summary-reader to
  genuine thinking partnership is on the roadmap and is what most of the
  prompt + eval work is pulling toward.
- **Built but underused:** Research panel (Ramp 1 application). The bridge
  from consumption to code exists; making it a habitual move is still in
  progress.
- **Built but underwhelming:** Recall (Ramp 2 retrieval). Currently naive
  vector search; needs entity-graph integration with knowledge-pipeline's
  wikis and better cross-content linking.
- **In-flight in knowledge-pipeline:** Entity wiki synthesis (Ramp 2
  retention's durable form). When this lands, "what do I know about X?"
  gets a single accumulating answer instead of a list of snippets.

PRs that strengthen one of the underbuilt, aspirational, or in-flight
pieces above are higher-leverage than PRs that polish the already-working
summary/Q&A layer.

## Decision rubric for future work

When evaluating a PR, feature, prompt change, or architectural decision, ask:

1. **Does it move us toward thinking-partner depth?** (vs. polishing the
   already-working summary/Q&A layer — bias toward closing the gap)
2. **Does it serve at least one exit ramp?** (Application via research panel
   OR retention via wiki/notes/vector)
3. **Does it strengthen the second brain over time?** (Entity wikis, vector
   store quality, structured notes, cross-content links)
4. **Is it voice-shaped where it should be?** (Don't add screen-only features
   when voice is the primary interface for that flow)

Work that doesn't pass any of these probably isn't worth doing right now. Work
that strengthens an underbuilt, aspirational, or in-flight piece (per the
trajectory above) beats work that polishes the already-working layer.

## Changelog

See [`CHANGELOG.md`](CHANGELOG.md) for release history and feature inventory. Each PR should add its entry under `[Unreleased]`.

## Documentation conventions

`ai-plannings/` and `ai-findings/` are **gitignored** — local-only scratch space for planning docs, field-test findings, ad-hoc investigations. They don't exist on a fresh clone, on GitHub, or for any other contributor.

Anything written into a **tracked** file (code comment, docstring, README, CHANGELOG entry, prompt design-notes header, plan reference) must be self-contained without those docs. Specifically:

1. **No links or path references to `ai-plannings/...` or `ai-findings/...`** in tracked content. They'll render as broken links on GitHub and dead refs in a fresh clone.
2. **No orphan tags** like `F14` / `F8` / `§5.2` that only make sense alongside the planning doc. Describe what the thing actually is or does. `"F14 — drop the content-type echo"` → `"Drop the redundant Content-type echo (the caller already supplies the value via a routing tag, nothing downstream reads it)."`
3. **Cite empirical evidence inline.** `"Baseline A/B at N=6 returned 3 ties + 1 inconsistent — evidence the proxy rubric flattens close pairs"` beats `"underperformed in testing"`.
4. **CHANGELOG entries can reference release numbers and tracked files** (anything in git is fair game), just not `ai-plannings/` / `ai-findings/`.

The gitignored docs are useful working memory while you draft a change — they're just not the reference of record once anything ships.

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
| `newsletter-eval` | `packages/eval` | Session evaluators (write-gate, markdown, latency, etc.) |
| `newsletter-mcp` | `packages/mcp` | MCP server exposing corpus + voice memory to Claude Code |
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

## Evaluation

See [`EVALS.md`](EVALS.md) for full documentation — scenario tests, session evaluators, content value analytics, and the improvement flywheel.

Quick start:
```bash
uv run poe test-eval                              # Run all eval scenarios
uv run poe test-eval-one stt                      # Run by name (substring match)
uv run python scripts/compare_eval.py results/a.json results/b.json  # Compare models
```

**Requires:** `.env.eval` with `EVAL_MODEL` and `EVAL_API_KEY` (see `.env.eval.example`).

## Entry Points (via `poe`)

```bash
uv run poe agent               # Run voice agent (console mode, loads .env)
uv run poe agent dev           # Run voice agent in dev mode
uv run poe frontend            # Run NiceGUI UI at http://127.0.0.1:8080 (loads .env)
```

## Datasette (DB Browser + JSON API)

Datasette serves `raw_store.db`, `sessions.db`, and `research.db` via web UI and JSON API on port 8081.

```bash
# Local: start via Docker
docker compose --profile tools up datasette

# Remote (Tailscale): https://<vm-tailnet-host>/db
# (Datasette is mounted under the /db/ prefix — `base_url` is set in
# docker-compose.yml so generated links stay under that path. Path routing
# is done by Caddy — see config/Caddyfile.)

# Remote (fallback): SSH tunnel to server's Datasette
uv run poe tunnel datasette
```

Dashboards (defined in `config/datasette-metadata.yaml`; paths shown with the `/db/` Caddy-mount prefix that docker-compose sets via `--setting base_url /db/`):
- **`/db/-/dashboards/product-review`** — weekly executive summary (used / useful / healthy / maintained). Date-range + source filters.
- **`/db/-/dashboards/content-health`** — ingestion silent-rot detector: per-source freshness, retry, and failure signals (raw_store only).
- **`/db/-/dashboards/content-engagement`** — did-I-actually-read-what-I-fetched view: ask / save / recall volumes plus content × usage juxtaposition.
- `/db/-/dashboards/lens-system` — per-turn lens injection deep-dive (transitional, retires when its config-ab successor ships).

JSON API endpoints (once running at `http://localhost:8083/db`, e.g. `http://localhost:8083/db/-/databases.json`):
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
    claude_cli.py         # Claude Code CLI helpers: run_claude(), run_claude_streaming(), sanitise_input()
    gmail/
      client.py           # OAuth 2.0 auth flow + Gmail service client
      ops.py              # list_messages, get_message_content, get_message_html_body, create_draft, send_draft
    notes.py              # Append-only markdown notes writer → data/notes/<date>_notes.md

  knowledge/src/knowledge/  # Scraping, parsing, stores — see packages/knowledge/README.md for the full layout
    parsers/              # Newsletter / feed / playlist parsers (medium, tldr, the_batch, boring_cashcow, rss_feed, youtube_playlist)
    fetcher/              # fetch_and_cache() — tiered article + podcast + YouTube fetch
    store.py              # raw_store.db — newsletters + contents
    session_store.py      # sessions.db — voice transcripts + facts
    research_store.py     # research.db — research panel state
    vector_store.py       # ChromaDB — chunk → embed → upsert, semantic search

  eval/src/eval/          # Evaluation harness — see packages/eval/README.md for the full layout
    post_session/         # Runtime scorers (23 modules): write_gate, markdown, pii, injection, latency, …
    benchmark/extraction/ # Offline A/B prompt-iteration harness (extract → score → LLM-judge → aggregate)

  mcp/src/mcp_server/    # MCP server — see packages/mcp/README.md for the full layout
    app.py                # FastMCP entry — `python -m mcp_server.app`
    resources.py          # 6 resource URI schemes (corpus, article, vector, session, note, extract)
    tools.py              # `search_knowledge` tool
    prompts.py            # /deep-dive, /extract-session-todos prompt handlers
    _internal/            # extraction_cache, redaction, uri — private to this package

services/
  agent/src/agent/        # LiveKit voice agent — see services/agent/README.md for the full layout
    agent.py              # NewsletterAssistant + AgentServer (LiveKit wiring, lens injection)
    model_factory.py      # LLM/TTS fallback chains from config/models.yaml
    sub_agent.py          # Standalone LLM calls outside ChatContext (extraction, summarisation)
    memory/               # context, lenses, summarize, connections
    subscriptions/        # from_email, from_rss, from_youtube — per-source fetchers
    tools/                # @function_tool registrations (content, subscriptions, knowledge, profile)
    evaluators/run.py     # Post-session evaluator orchestrator + Langfuse posting
    prompts/              # main_agent.md, extraction.txt, session_summary.txt

  frontend/src/frontend/  # NiceGUI web UI (served on port 8080)
    app.py                # Entrypoint — ui.run()
    page.py               # Single-page layout: header, drawer (articles + search), voice session, transcript, notes
    research.py           # Research tab — Claude/Gemini CLI chat with multi-context picker (articles + codebases)
    data.py               # Async data layer — facade over store modules (all DB I/O goes through here)
    ui_helpers.py          # Shared UI primitives: delete dialogs, chat messages, scroll, constants
    prompt.py             # Prompt templates for Claude CLI: system prompt + user prompt builder
    routes.py             # FastAPI GET /token — issues LiveKit JWT and dispatches agent to room
    livekit_widget.py     # HTML/JS widget for LiveKit audio (WebSocket push to NiceGUI)
    theme.py              # Doom-64 theme: oklch colors, CSS variables, Quasar color mapping
    styles.css            # Global CSS: theme overrides, chat bubbles, drawer, mobile responsive
    static/
      manifest.json       # PWA web app manifest (enables "Install app" on Android Chrome)
      icons/              # PWA icons (192x192, 512x512)

mobile/                   # Capacitor Android wrapper (see mobile/README.md)
  capacitor.config.ts       # App config — server URL, app name, edge-to-edge
  android/                  # Android project (Gradle, Java, resources)
    app/src/main/java/com/newsletter/assistant/
      MainActivity.java     # Bridge setup (WebMessageListener), permissions, retry page
      AudioForegroundService.java  # Foreground service — notification + wake lock for background audio

config/                   # Runtime config files (not gitignored)
  models.yaml             # LLM primary/fallback chain + TTS voice config
  subscriptions.yaml      # Subscription registry: name → Gmail query / feed_url / playlist_url; type ∈ {email_listing, email_content, rss_podcast, youtube_playlist}
                          #   youtube_playlist: preferred over rss_podcast when the show has a YouTube channel (captions are cheaper than Whisper)
  quick_replies.yaml      # UI quick-reply chip labels and messages
  speech_replacements.yaml  # TTS normalisation regex rules (markdown stripping, acronym expansion)
  datasette-metadata.yaml   # Datasette plugin config (dashboards, etc.)
  lenses.yaml               # Lens definitions for context-injection system (loaded by agent memory/lenses.py)
  relations.yaml            # Relation taxonomy for the facts table (loaded by core/relations.py)
  langfuse_scores.yaml      # Score config descriptions for Langfuse dashboard (applied via scripts/setup-langfuse.sh)
  help.yaml                 # Pre-rendered /help response read aloud by the agent (zero token cost per turn)
  themes/                   # UI theme YAML files (e.g. doom-64.yaml) loaded by the frontend
  Caddyfile                 # Caddy path router: / → frontend, /mcp → MCP, /db → datasette, /logs → dozzle, /dags → dagster (host)

data/                     # Runtime — gitignored
  raw_store.db            # Medium articles SQLite store (back this up)
  the_batch.db            # The Batch newsletter SQLite store
  boring_cashcow.db       # Boring Cash Cow newsletter SQLite store
  sessions.db             # Voice session transcripts + user preferences
  research.db             # Research panel sessions, messages, contexts, documents
  notes/                  # Saved voice session notes (markdown per day)
  chroma/                 # ChromaDB vector index (rebuildable from raw_store.db)
  research_output/        # Markdown documents written by Claude during research sessions
  research_context/       # Temp article files for Claude to Read (auto-generated)
  codebases/              # Git repos for research panel context picker (symlinks locally, cloned on deploy)

creds/                    # GCP OAuth credentials — gitignored
  credentials.json        # Download from Google Cloud Console
  token.json              # Auto-generated on first run

docker/                   # Per-service Dockerfiles
  agent/Dockerfile
  frontend/Dockerfile
  mcp/Dockerfile          # MCP server (FastMCP) — `python -m mcp_server.app`
  datasette/Dockerfile    # Datasette web UI + JSON API for DB inspection

k8s/                      # Kubernetes deployment manifests (K3s)
  namespace.yaml
  pvc.yaml
  kustomization.yaml
  agent/deployment.yaml
  frontend/deployment.yaml, ingress.yaml, service.yaml
  cert-manager/cluster-issuer.yaml

results/                  # Eval JSON output (gitignored) — written by `uv run poe test-eval`

scripts/                  # Deployment & utility scripts
  bootstrap-hcloud.sh     # Hetzner Cloud server provisioning
  bootstrap-k3s.sh        # K3s cluster setup
  deploy-hcloud.sh        # Deploy to Hetzner
  deploy-pi.sh            # Deploy to Raspberry Pi
  reembed.py              # Re-embed all content in ChromaDB
  headless_browser.py     # Headless browser scraping utility
  compare_eval.py         # Compare eval results across models (N-way, colored output)
  run_extraction_eval.py  # Offline extraction benchmark runner (see packages/eval/README.md)
  setup-youtube-proxy.sh  # Install microsocks SOCKS5 proxy on Pi for YouTube transcript fetching
  setup-langfuse.sh       # Create Langfuse score configs from config/langfuse_scores.yaml
  setup-tailscale.sh      # Configure Tailscale on deploy target
  generate-local-ca-cert.sh  # Generate local CA cert for HTTPS dev (Caddy)
  migrate_content_origin.py  # One-time migration: backfill content_origin column in raw_store.db
  migrate_research_db.py     # One-time migration: schema updates to research.db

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
LLM:  OpenAI gpt-4.1-mini (primary, 5s timeout) → Ollama qwen3.5:cloud (fallback)
TTS:  Kokoro (local, http://localhost:3000/v1) → OpenAI gpt-4o-mini-tts (fallback)
```

**Content fetcher tiers** (`knowledge/fetcher/orchestrator.py`):
```
YouTube:    youtube-transcript-api (captions)
Podcast:    httpx download → Groq Whisper (+ ffmpeg chunking if >25MB)
Medium:     Jina Reader → mediumapi.com (RapidAPI)
Other URLs: Jina Reader → Tavily
```
`fetch_and_cache(url)` is the single entry point — every successful fetch is persisted to `raw_store` automatically.

**Sub-agent extraction** (`agent/sub_agent.py`): Article fetch tools (`fetch_subscription_item`, `fetch_user_content`) pass raw content through a cheap sub-agent LLM that extracts key arguments, quotes, data, and conclusions (~2-3K chars). Raw content never enters the main agent's ChatContext. `ask_about_content` loads full content from SQLite for deep-dive follow-ups.

**YouTube proxy** *(cloud deployments only)*: YouTube blocks caption requests from cloud IPs. Run `scripts/setup-youtube-proxy.sh` on the Pi to set up a SOCKS proxy, then set `YOUTUBE_PROXY_URL` in the server's `.env`.

**Research panel** (frontend Research tab):
```
Claude CLI:  claude -p --output-format stream-json --verbose
Auth:        CLAUDE_CODE_OAUTH_TOKEN (1-year token via `claude setup-token`)
Tools:       Read, Glob, Grep, Write (Bash and Edit denied)
Context:     Articles (written to data/research_context/ files) + Codebases (--add-dir)
Storage:     data/research.db (sessions, messages, contexts, documents)
Output:      data/research_output/*.md (analysis documents Claude writes)
```

**Data:** Back up all `data/*.db` files. The ingestion pipeline lives in a separate repo (`knowledge-pipeline`).

## MCP Server Configuration

`newsletter-assistant` runs in `docker-compose` on the Hetzner VM (alongside the agent + frontend), exposed over Tailscale Serve at `https://<vm-tailnet-host>/mcp`. The frontend, MCP, Datasette, and Dozzle all share port 443 via path-routing through a Caddy sidecar (`config/Caddyfile`) — Tailscale Serve is mounted once at root pointing at Caddy on port 8083. Run `./scripts/deploy-hcloud.sh serve` once per host to apply that single mount. Authentication is **network-level via Tailnet membership** — the MCP server itself has no application-layer auth.

Add to your local `.mcp.json`:

```json
{
  "mcpServers": {
    "newsletter-assistant": {
      "type": "http",
      "url": "https://<vm-tailnet-host>/mcp"
    }
  }
}
```

Replace `<vm-tailnet-host>` with the VM's Tailscale MagicDNS name (find via `ssh <vm> 'tailscale status'`). Both your laptop and the VM must be on the same Tailnet.

The container needs `MCP_ALLOWED_HOSTS=<vm-tailnet-host>` in `.env` so FastMCP's DNS-rebinding-protection middleware accepts the Tailnet hostname (FastMCP only allows localhost variants by default). Without this you'll get `421 Invalid Host header`.

Other paths on the same hostname (path routing via Caddy — `config/Caddyfile`):
- `https://<vm-tailnet-host>/` — frontend
- `https://<vm-tailnet-host>/db` — Datasette DB browser (`tools` profile)
- `https://<vm-tailnet-host>/logs` — Dozzle container log viewer (`tools` profile)
- `https://<vm-tailnet-host>/dags` — Dagster UI (knowledge-pipeline runs as a separate compose project; webserver is exposed on the host at 127.0.0.1:3030 and Caddy reaches it via `host.docker.internal:3030`. Dagster must be started with `--path-prefix=/dags`)

The server exposes:
- **Resources:** `corpus://stats`, `article://{source}/{id}`, `extract://{schema}/{id}`, `vector://neighbors/{id}`, `session://transcript/{id}`, `note://daily/{date}`
- **Tools:** `search_knowledge` (articles + sessions + notes)
- **Prompts:** `/deep-dive`, `/extract-session-todos`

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
   - `YOUTUBE_PROXY_URL` *(optional — SOCKS proxy for YouTube on cloud, e.g. `socks5://<pi-tailscale-ip>:1080`)*
   - `CLAUDE_CODE_OAUTH_TOKEN` *(research panel — long-lived token from `claude setup-token`)*
   - `CODEBASES_DIR` *(optional — default `data/codebases`, directory containing repos for research context)*
   - `DATA_DIR` *(optional — default repo-relative `data/`; override to relocate all SQLite DBs, ChromaDB, notes, research output. Containers should set explicitly.)*
   - `CONFIG_DIR` *(optional — default repo-relative `config/`; override to relocate all YAML config files. Containers should set explicitly.)*
   - `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` *(Phase 2+)*
3. `uv` installed
4. `ffmpeg` installed *(required for podcast audio chunking via pydub)*
5. Ollama running with `qwen3.5:cloud` model pulled (fallback LLM)
6. Kokoro TTS server running at `http://localhost:3000/v1` *(optional — falls back to OpenAI TTS)*
