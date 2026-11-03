# newsletter-mcp

MCP server exposing the corpus, voice-session transcripts, and notes to Claude Code (or any MCP client). FastMCP-based, runs in Docker, fronted by Caddy + Tailscale Serve in production.

## What's exposed to MCP clients

| Surface | Item | What it returns |
|---|---|---|
| Resource | `kos://report/corpus-stats`               | Corpus-wide counts + last-updated timestamps; `vector_index` includes `contents`, `conversations`, and `notes` counts; includes a `briefs` count |
| Resource | `kos://piece/article/{content_id}`        | Article metadata + 2.5k summary |
| Resource | `kos://view/article/{content_id}/full`    | Article metadata + full body, up to 200k (`truncated` when cut) |
| Resource | `kos://view/article/{content_id}/extract/{schema}` | Cached sub-agent extractions (`claims`, `quotes`, `data`, `conclusions`) |
| Resource | `kos://query/neighbors/{content_id}`      | Top-10 semantic neighbours (article piece URIs) + similarity scores |
| Resource | `kos://piece/session/{session_id}`        | PII-scrubbed transcript + summary + redaction count |
| Resource | `kos://piece/note/{note_id}`              | One note by its filename stem; returns `{note_id, date, title, session_id, char_count, content}` |
| Resource | `kos://query/notes-by-date/{date}`        | Day aggregate of every per-note file dated `date` (concat of `## <title>` + `> **Source:**` + body blocks); returns `{date, note_count, note_ids[], char_count, content}` |
| Resource | `kos://query/notes`                       | Metadata-only listing of all notes, newest first (no body) — `{note_id, date, title, source, url, session_id, entities, promote, updated_at}` per row |
| Resource | `kos://query/briefs`                      | Metadata-only listing of all briefs, newest first (no body) |
| Resource | `kos://piece/brief/{brief_id}`            | Full brief by id — metadata + body from `data/briefs/<date>_<slug>.md`; a read-time source-provenance block is appended to `content` when the brief has `related_artifacts` |
| Resource | `kos://piece/wiki/{entity_id}`            | Full kp entity wiki page — summary, `has_derived`, body, `## <Section>` split, related titles, source refs; backed by `knowledge.wiki_pages.fetch_entity`; raises `LookupError` when the entity is pruned or absent |
| Tool     | `search_knowledge(query, sources, k, since)` | Semantic search across articles, notes, sessions, and the entity wiki (`sources` subset of `["articles", "notes", "sessions", "wiki"]`) |
| Tool     | `update_brief_status(brief_id, status)`   | Apply-ramp write-back — flip a brief to `done`/`dropped`/`drafted` |
| Tool     | `update_note_content(note_id, old_str, new_str)` | Edit-tool-style surgical replace inside one voice note's body (frontmatter is off-limits); `note_id` = filename stem of a `data/notes/<date>_<slug>-<shortid>.md` file, surfaced by `kos://query/notes` |
| Prompt   | `/deep-dive {article_id}`                 | System+user messages for structured analysis |
| Prompt   | `/extract-session-todos [{session_id}]`   | Action-item extraction from a session transcript |

Every URI is `kos://<class>/...`: `piece` (one item; `search_knowledge` returns only these), `view` (another rendering of a piece), `query`, `report`. An id is one path segment, percent-encoded with `urllib.parse.quote(id, safe=":")`, so an article whose id contains a URL stays one segment; build URIs with `mcp_server._internal.uri`.

## Folder layout

```
packages/mcp/
├── README.md                          ← this file
├── src/mcp_server/
│   ├── app.py                         ← FastMCP entry — `python -m mcp_server.app`
│   ├── resources.py                   ← pure handler functions behind the 12 `kos://` resources
│   ├── tools.py                       ← search_knowledge (articles/notes/sessions/wiki) + update_brief_status + update_note_content handlers
│   ├── prompts.py                     ← /deep-dive, /extract-session-todos handlers
│   ├── prompt_templates/              ← LLM-facing prompts (8 .txt files)
│   │   ├── deep_dive_system.txt
│   │   ├── deep_dive_user.txt
│   │   ├── extract_claims.txt
│   │   ├── extract_conclusions.txt
│   │   ├── extract_data.txt
│   │   ├── extract_quotes.txt
│   │   ├── extract_session_todos_system.txt
│   │   └── extract_session_todos_user.txt
│   └── _internal/                     ← implementation detail — not for external consumers
│       ├── extraction_cache.py        ← caches sub-agent extractions in corpus.db.extractions
│       ├── redaction.py               ← PII scrubber (reuses eval.session_scores.pii regexes)
│       └── uri.py                     ← `kos://` id segment encoding/decoding + piece URIs
└── pyproject.toml
```

## Cross-package dependencies

- **`core.config`** — `settings` for default DB / Chroma paths
- **`knowledge.store`** — `get_content_by_id`, `count_contents`
- **`knowledge.vector_store`** — `search`, `search_conversations`, `search_notes`, `search_wiki`
- **`knowledge.wiki_pages`** — `fetch_entity` (backs `kos://piece/wiki/{entity_id}`)
- **`knowledge.session_store`** — `get_session`, `get_session_turns`, `get_recent_sessions`
- **`eval.session_scores.pii`** — regex constants for the redaction wrapper
- **`core.llm`** — `call()` for cache-miss extraction calls (chain construction is handled inside `core.llm` directly; no runtime registration needed)

`resources.py` and `tools.py` are pure handlers — production paths are injected by `app.py`'s FastMCP wrappers, which is what makes them unit-testable.

## Running it

**Production** (Docker, behind Caddy + Tailscale):
- `docker/mcp/Dockerfile` runs `python -m mcp_server.app`. Service `mcp_server` in `docker-compose.yml` listens on `:8082` inside the container. Caddy (port 8083) path-routes `/mcp` to it; Tailscale Serve exposes Caddy on the Tailnet at `https://<vm>/mcp`.

**Dev / local:**
```bash
MCP_PORT=8082 MCP_ALLOWED_HOSTS=<your-tailnet-host> uv run python -m mcp_server.app
```

**Env vars:**
- `MCP_PORT` (default 8082)
- `MCP_HOST` (default `127.0.0.1`; container sets `0.0.0.0`)
- `MCP_ALLOWED_HOSTS` — comma-separated; **required** for non-localhost hostnames. FastMCP's DNS-rebinding-protection middleware only allows localhost variants by default — without this you'll get `421 Invalid Host header` from Tailnet clients.
- `DATA_DIR`, `CONFIG_DIR` — set explicitly inside the container (mounted at `/app/data`, `/app/config`).

Clients add this to their `.mcp.json`:
```json
{ "mcpServers": { "newsletter-assistant": { "type": "http", "url": "https://<vm-tailnet-host>/mcp" } } }
```

## Notable quirks

- **Extraction cache versioning** — `_internal/extraction_cache.py` keys on `(content_id, schema, prompt_version)`. Bump `EXTRACTION_PROMPT_VERSION` to force re-extraction across all articles. JSON parse failures don't poison the cache (next call retries).
- **Id segments** — a `kos://` id is the stored id percent-encoded as one segment (`quote(id, safe=":")`), because FastMCP matches template params with `[^/]+` and does not decode them. Build URIs with `_internal/uri.py` (`piece_uri`, `encode_id_segment`) and decode in the handler (`decode_id_segment`); don't open-code it elsewhere.
- **PII redaction** — wraps every transcript / session response. Reuses `eval.session_scores.pii` regexes (single source of truth — keep them in sync). Tracks redaction count so callers know if data was scrubbed.
- **Budget limits** — transcripts 50 KB, full article content 200 KB. Truncation flags are surfaced in the response.
- **Auth model** — none at the application layer. Authorisation = Tailnet membership.

## How to extend

**New resource URI** — handler in `resources.py`, register decorator in `app.py`.
**New tool** — handler in `tools.py`, register decorator in `app.py`.
**New prompt** — template files in `prompt_templates/`, handler in `prompts.py`, decorator in `app.py`.
**New extraction schema** — add `extract_{schema}.txt` template + extend `SCHEMAS` in `_internal/extraction_cache.py`. Cache table: `corpus.db.extractions`.
