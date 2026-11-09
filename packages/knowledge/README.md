# newsletter-knowledge

Scraping, parsing, and persistence layer for the voice-AI assistant. Pure library — no CLI of its own. Consumed by `services/agent/`, `packages/mcp/`, and `scripts/`.

## What lives here

| Subsystem | What it does | Outputs to |
|---|---|---|
| `parsers/`  | Convert newsletter emails / RSS feeds / YouTube Atom feeds into `SubscriptionItemRef` listings; also exposes `fetch_feed()` for the RSS-XML HTTP wrapper | (returned as Python objects) |
| `fetcher/`  | URL classification + dispatch to kp's standalone fetcher service over the shared `kos-network` — both fetch (`/v1/fetch`) and LLM extraction (`/v1/extract`) — plus one local tier, `kp_queue_cache` | `data/corpus.db` (auto-cached) |
| `store.py`  | Raw content + newsletter SQLite (`contents`, `newsletters`, `entities`, `topic_attrs` tables) | `data/corpus.db` |
| `session_store.py` | Per-session audit: voice transcripts, tool calls, LLM events, policy log, core.llm call payloads (input + output); `lens_log` table is frozen as of v0.31.0 (no new rows written) | `data/sessions.db` |
| `user_store.py` | User-level memory: facts triplets, facts_history audit, canonical Profile Card (`profile_attrs`), versioned copies of the user's Notion context pages (`context_pages`) | `data/user_model.db` |
| `_db.py` | `make_lazy_connect` factory (lazy DDL init + migrations, one lock per store) + `_connect` context manager (WAL + FK pragmas, per-call connection) + four shared helpers (`now_iso`, `parse_iso`, `json_encode_optional`, `json_decode_optional`). Used by the three SQLite-backed stores (`store.py`, `session_store.py`, `user_store.py`). | — |
| `profile_vocab.py` | `PROFILE_ATTRIBUTES` controlled vocabulary (5 canonical keys) | (in-process constant) |
| `profile_processor.py` | Background `regenerate_profile_card` — triggered from fact-write hooks, calls `core.llm.call_structured` (returns a `ProfileCard` pydantic instance), persists via `apply_profile_diff` | `data/user_model.db` (`profile_attrs`) |
| `vector_store.py` | Read-only consumer of the shared knowledge-pipeline Chroma (HTTP); reads `contents` and `wiki` (and counts `conversations` and `notes` for MCP corpus-stats); queries embed with OpenAI `text-embedding-3-small` via `query_embeddings=`; `enrich_articles()` fills `url`/`author` from corpus by `content_id` (producer omits them); `search_wiki()` returns `WikiHit` objects over kp's entity-summary collection — uses `get_collection` (not `get_or_create`) so a missing collection degrades to no hits rather than silently creating an empty one. Used by the frontend and MCP resources; voice `recall` and MCP `search_knowledge` go through `searcher_client.py` | shared Chroma server (owned by knowledge-pipeline) |
| `searcher_client.py` | HTTP client for kp's searcher, `POST /v1/search` (hub search contract v2); `search()` returns the parsed response; raises `SearchBusy` on a 429 and `SearchUnavailable` on any other unusable reply, so a failure never reads as nothing found | kp searcher service (`SEARCHER_URL`) |
| `wiki_pages.py` | Read-only adapter over kp's synthesized entity wiki on the RO `/kp-data` bind mount; `fetch_entity(entity_id, expected_page_hash)` resolves an entity via `_index/resolve.json`, reads the rendered `.md` frontmatter into a `WikiPage` (summary + related-title tie-backs); the user-claims flag is sourced from the `resolve.json` entity entry, not the `.md` frontmatter (kp stamps it there, not on the page), reading `has_user_claims` first and falling back to the legacy `has_derived`; returns `None` on any missing/malformed/pruned input; never reads `wiki.db` | (returned as Python objects) |

## Folder layout

```
packages/knowledge/
├── README.md                          ← this file
├── src/knowledge/
│   ├── store.py                       ← corpus.db (newsletters + contents + entities + topic_attrs)
│   ├── _db.py                         ← make_lazy_connect factory + _connect primitive + shared helpers (now_iso / parse_iso / json_encode_optional / json_decode_optional); used by the three SQLite-backed stores (store.py, session_store.py, user_store.py)
│   ├── session_store.py               ← sessions.db audit side (sessions, events, tool_calls, llm_events, policy_log, core_llm_calls; lens_log frozen v0.31.0; legacy turns cut over to events — readers get the old shape via get_session_turns)
│   ├── user_store.py                  ← user_model.db (facts, facts_history, profile_attrs, context_pages)
│   ├── profile_vocab.py               ← PROFILE_ATTRIBUTES controlled vocabulary (role/project/expertise/curiosity/preference)
│   ├── profile_processor.py           ← background Profile Card regen (core.llm.call_structured → ProfileCard → apply_profile_diff)
│   ├── vector_store.py                ← read-only ChromaDB HTTP consumer (contents / wiki; producer: knowledge-pipeline); WikiHit dataclass + search_wiki()
│   ├── searcher_client.py             ← HTTP client for kp's searcher POST /v1/search (voice recall, MCP search_knowledge)
│   ├── wiki_pages.py                  ← read-only adapter over kp's entity-wiki pages on /kp-data mount; fetch_entity() → WikiPage (summary + related titles); degrades to None on missing/malformed/pruned input
│   ├── parsers/                       ← newsletter / feed parsers
│   │   ├── data_models.py             ← SubscriptionItemRef
│   │   ├── medium.py
│   │   ├── tldr.py
│   │   ├── the_batch.py
│   │   ├── boring_cashcow.py
│   │   ├── rss_feed.py                ← RSS/Atom parse + fetch_feed() HTTP wrapper
│   │   └── youtube_playlist.py        ← YouTube playlist/channel Atom feed
│   └── fetcher/
│       ├── orchestrator.py            ← fetch_and_cache() — single entry point, dispatches to kp service
│       ├── service_client.py          ← HTTP client for kp's POST /v1/fetch (sync + async)
│       ├── extract_client.py          ← HTTP client for kp's POST /v1/extract (narrative + topic card + follow-ups)
│       ├── url_kinds.py               ← URL classifiers (arxiv/youtube/facebook/pdf/audio) + ID extractors
│       ├── data_models.py             ← FetchResult dataclass
│       └── kp_queue.py                ← Local tier: kp's queue.db extraction cache (kp_queue subscription only)
└── pyproject.toml
```

## Public API

Top-level entry points consumers should use:

```python
# Stores
from knowledge import store, session_store, user_store, vector_store, wiki_pages

# Profile Card (canonical per-user memory, derived from facts)
from knowledge.user_store import get_profile_card, apply_profile_diff
from knowledge.profile_processor import regenerate_profile_card, schedule_regeneration, register_trace_id_provider
from knowledge.profile_vocab import PROFILE_ATTRIBUTES

# Fetch (single entry point, source-aware tier routing, auto-caches to corpus)
from knowledge.fetcher import fetch_and_cache, is_arxiv_url, is_medium_url, source_key_for_url, tiers_for_url
from knowledge.fetcher.orchestrator import normalize_url

# Parsers — used by services/agent/subscriptions/
from knowledge.parsers import tldr, medium, rss_feed, youtube_playlist, the_batch, boring_cashcow
```

Consumers:
- **`services/agent/`** — every store, all parsers, `fetch_and_cache`
- **`packages/mcp/`** — `vector_store.search_*`, `store.get_content_by_id`, `session_store.get_session*`, `wiki_pages.fetch_entity`
- **`scripts/`** — `fetch_and_cache`, `store` upsert helpers (re-embed, backfill jobs)

## Fetcher dispatch

`fetch_and_cache(url)` checks the local cache first; on miss it dispatches to kp's standalone fetcher service (`POST {FETCHER_URL}/v1/fetch`) for every URL kind kp handles — article/web, arxiv, youtube, medium, pdf, facebook, podcast. The service owns the tier cascade; NA receives `markdown`, `tier_used`, `tier_log`, `etag`, and metadata back. The one NA-local tier left is `kp_queue_cache`, which the kp_queue subscription handler prepends to short-circuit when kp has already extracted a URL into its `queue.db`.

Per-tier API keys (Jina, RapidAPI, Tavily, LlamaParse, YouTube SOCKS proxy) live in kp's env, not NA's. Failures during a kp deploy window surface as `ServiceFetchFailed(retryable=True)`; the orchestrator writes a `snippet_only` row instead of crashing.

The dispatch contract and the recipe for adding a URL kind are the two sections above — the fetcher package carries no README of its own.

State machine on each cached row:
- `scrape_status`: `pending → snippet_only → partial → full` (advances only, never regresses)
- `vector_status`: `pending → indexing → indexed → skip`
- `fetch_tier`: which tier won (set by kp's service for service-backed kinds)
- `fetch_attempts`: how many tries (escalation log)

## Notable quirks

- **Deterministic content IDs** — `source_key::identity` format keeps re-fetches idempotent across runs.
- **Vector store is read-only** — `vector_store.py` is a consumer: it connects via `chromadb.HttpClient` to the shared knowledge-pipeline Chroma server and never chunks, embeds, or writes locally. Queries embed with OpenAI `text-embedding-3-small` (1536-dim, matching the producer). The `wiki` collection is fetched with `get_collection` (not `get_or_create`) — before kp's wiki-ingest populates it, the missing collection degrades to an empty hit list without side-effect-creating it. The `briefings` collection (chunked brief markdown produced by kp; the producer stamps each chunk's `source_ref` as `local:<filename>`) goes through the standard `get_or_create` episodic path like `notes`/`contents` — so a missing collection is created empty and simply returns no hits (harmless: kp's populate also uses `get_or_create`). Recall across all five collections is eventually consistent with the producer's ingest schedule.
- **Wiki pages are read-only filesystem reads** — `wiki_pages.py` reads kp's rendered `.md` files and `_index/resolve.json` on the RO `/kp-data` bind mount. It never connects to `wiki.db`. Any missing, malformed, or pruned page degrades to `None`; the episodic recall lanes answer regardless. `WikiPage.has_derived` is read from the `resolve.json` entity entry, not the page's own `.md` frontmatter — kp stamps the flag only on the resolve entry. Since kp 0.36.8 that entry carries **two spellings of the same value**: `has_user_claims` is read first, `has_derived` is the legacy fallback (`_USER_CLAIMS_KEYS`, first match wins). The field on `WikiPage` keeps the old name deliberately, so the public `kos://piece/wiki/` MCP payload key does not move.
- **`kp_queue_cache` reads the narrative in two storage shapes** — `kp_queue.py`'s `_narrative_text` discriminates on `extraction_calls.schema_name`: `NULL` means kp wrote the narrative as plain headed markdown (the original shape), any other value means kp wrote it as JSON keyed by section. `_render_sections` renders the JSON shape back into the same headed markdown, generically over whatever keys are present, so a new kp section ships without an NA-side schema change.
- **Both narrative paths share one renderer** — `kp_queue.render_narrative_sections` is called by the `kp_queue_cache` read path above *and* by the live extraction path in `agent/tools/_common.py`, so a section renders identically whether it was read back from kp's `queue.db` or returned by `/v1/extract`. It returns `""` rather than partial prose when any section is off-contract. It also does its own non-dict check on its `sections` argument rather than trusting the caller to have done one — neither caller can promise a dict (one reads a raw sqlite value, the other an unvalidated HTTP body), and the live extraction path used to hand it `results.payloads["narrative"]` straight from `/v1/extract`'s JSON with no type check in between.
- **Extraction is dispatched, not run here** — `extract_client.py` wraps `POST /v1/extract`, asking for the narrative, topic card and follow-ups in one request so they share a prompt-cache prefix. A partial batch arrives as a 200 with entries in `errors`, so one failed task leaves its siblings usable. A 200 whose body doesn't match the documented envelope — not JSON, not an object, `results`/`errors`/`calls` not a list of objects, or a `results`/`errors` entry missing its `task` key — raises `ExtractionUnavailable` rather than parsing partially; callers already catch that exception and fall back to the raw article, the same door a timeout uses. `content_type_for_source` maps NA's source keys onto kp's taxonomy; kp does not validate the value, so an unmapped key silently takes each prompt's generic branch rather than erroring.

## How to extend

**Add a new parser:**
1. Drop a module in `src/knowledge/parsers/`, returning `list[SubscriptionItemRef]` from `data_models.py`.
2. Mirror an existing parser's shape (`tldr.py` is the most thorough — handles shortlink resolution, dedup, nav-filtering).
3. Wire it from `services/agent/subscriptions/` (one fetcher per source type).
4. Add the subscription to `config/subscriptions.yaml`.

**Add a new URL kind / fetcher tier:**
Default: add it kp-side (the standalone fetcher service). NA picks it up automatically — register a new classifier in `url_kinds.py`, map it in `orchestrator.source_key_for_url`, add the name to `_SERVICE_BACKED_KINDS`. Only add an NA-local tier (like `kp_queue_cache`) if the work genuinely doesn't belong in the service (cross-repo direct read, NA-specific cache, etc.) — then register in `orchestrator._LOCAL_TIER_FETCHERS` + `core/config_loaders.KNOWN_TIERS`.

**Query content:**
- By URL/ID: `store.get_content_by_id()` / `store.get_content_by_url()`
- By semantic similarity: `vector_store.search()`
- Across every lane (corpus, sessions, notes, briefs, wiki): `searcher_client.search()` → kp's searcher response (hub search contract v2)
- By entity wiki: `vector_store.search_wiki()` → `list[WikiHit]` (summary-only hits); then `wiki_pages.fetch_entity(entity_id, expected_page_hash)` → `WikiPage` for the full page (related titles, sources, stale flag)
- Topic Card prompt provenance: `store.get_topic_card_generator_version(content_id)` returns the `generator_version` of the currently-valid Topic Card (or `None`). No production caller today; it lets analytics join back to the extraction prompt label even after re-extraction closes the historical row. The label names a knowledge-pipeline prompt — this repo stopped running extraction itself and reads the label off kp's reply.

**Track sessions (audit):**
- `session_store.create_session()` + `record_message()` / `record_tool_call()` / `append_llm_event()` / `append_policy_log()`

**User memory (facts + canonical profile):**
- `user_store.add_fact()` / `update_fact()` / `remove_fact()` — automatically fire `schedule_regeneration()` so the canonical Profile Card stays in sync
- `user_store.get_profile_card()` — read the currently-valid Profile Card as `{attribute: value}`
- `user_store.is_profile_stale()` — cheap predicate for whether facts changed since the last regen; no production caller today

**User context pages (Notion copies):**
- `user_store.upsert_context_page()`: insert or version a page keyed by `notion_page_id`; returns `"created"` or `"new_version"`
- `user_store.close_context_pages_except()`: close every current page not in a given id set (pages removed from Notion); returns the count
- `user_store.list_current_context_pages()`: current pages, most recently edited first

## Data files managed

- `data/corpus.db` — newsletters + contents + entities + topic_attrs (back up regularly)
- `data/sessions.db` — voice transcripts + per-session audit
- `data/user_model.db` — facts + facts_history + canonical Profile Card (`profile_attrs`) + Notion context pages (`context_pages`)
- shared Chroma server (knowledge-pipeline) — vector indexes for all five collections (`contents`, `conversations`, `notes`, `wiki`, `briefings`); not owned or written by this package
