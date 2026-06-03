# newsletter-knowledge

Scraping, parsing, and persistence layer for the voice-AI assistant. Pure library — no CLI of its own. Consumed by `services/agent/`, `packages/mcp/`, and `scripts/`.

## What lives here

| Subsystem | What it does | Outputs to |
|---|---|---|
| `parsers/`  | Convert newsletter emails / RSS feeds / YouTube Atom feeds into `SubscriptionItemRef` listings | (returned as Python objects) |
| `fetcher/`  | Tiered article + podcast + YouTube fetch with waterfall fallback | `data/raw_store.db` (auto-cached) |
| `store.py`  | Raw content + newsletter SQLite (`contents`, `newsletters`, `entities` tables) | `data/raw_store.db` |
| `session_store.py` | Per-session audit: voice transcripts, tool calls, LLM events, policy log, core.llm call payloads (input + output); `lens_log` table is frozen as of v0.31.0 (no new rows written) | `data/sessions.db` |
| `user_store.py` | User-level memory: facts triplets, facts_history audit, canonical Profile Card (`profile_attrs`) | `data/sessions.db` |
| `_db.py` | Shared sqlite3 connection helper (WAL + FK pragmas) for `session_store` and `user_store` against `data/sessions.db` | — |
| `profile_vocab.py` | `PROFILE_ATTRIBUTES` controlled vocabulary (5 canonical keys) | (in-process constant) |
| `profile_processor.py` | Background `regenerate_profile_card` — triggered from fact-write hooks, calls `core.llm.call_structured` (returns a `ProfileCard` pydantic instance), persists via `apply_profile_diff` | `data/sessions.db` (`profile_attrs`) |
| `research_store.py` | Research panel sessions + documents | `data/research.db` |
| `vector_store.py` | ChromaDB chunking + embedding + semantic search | `data/chroma/` |

## Folder layout

```
packages/knowledge/
├── README.md                          ← this file
├── src/knowledge/
│   ├── store.py                       ← raw_store.db (newsletters + contents + entities)
│   ├── _db.py                         ← shared sqlite3 connection primitive for sessions.db
│   ├── session_store.py               ← sessions.db audit side (sessions, turns, tool_calls, llm_events, policy_log, core_llm_calls; lens_log frozen v0.31.0)
│   ├── user_store.py                  ← sessions.db user side (facts, facts_history, profile_attrs)
│   ├── profile_vocab.py               ← PROFILE_ATTRIBUTES controlled vocabulary (role/project/expertise/curiosity/preference)
│   ├── profile_processor.py           ← background Profile Card regen (core.llm.call_structured → ProfileCard → apply_profile_diff)
│   ├── research_store.py              ← research.db (research panel state)
│   ├── vector_store.py                ← ChromaDB (chunked articles, conversations, notes)
│   ├── parsers/                       ← newsletter / feed parsers
│   │   ├── data_models.py             ← SubscriptionItemRef
│   │   ├── medium.py
│   │   ├── tldr.py
│   │   ├── the_batch.py
│   │   ├── boring_cashcow.py
│   │   ├── rss_feed.py                ← podcast RSS/Atom (audio enclosures)
│   │   └── youtube_playlist.py        ← YouTube playlist/channel Atom feed
│   └── fetcher/
│       ├── README.md                  ← tier contract + registration recipe
│       ├── orchestrator.py            ← fetch_and_cache() — single entry point
│       ├── data_models.py             ← FetchResult dataclass
│       ├── validator.py               ← is_valid_content() — paywall/Cloudflare detection
│       ├── jina.py                    ← Tier: Jina Reader (r.jina.ai)
│       ├── rapid_api.py               ← Tier: mediumapi.com (Medium-only)
│       ├── tavily.py                  ← Tier: Tavily Extract (non-Medium fallback)
│       ├── youtube_api.py             ← Tier: youtube-transcript-api
│       ├── podcast.py                 ← Tier: httpx download → Groq Whisper
│       ├── arxiv_fetcher.py           ← Tier: arxiv API + pymupdf4llm PDF→markdown
│       ├── pdf_extract.py             ← Shared pymupdf4llm extractor (used by arxiv + pdf tiers)
│       ├── pdf_fetcher.py             ← Tier: generic PDF URLs (pymupdf4llm only)
│       ├── facebook_scraper_api4.py   ← Tier: Facebook posts (RapidAPI scraperapi4)
│       ├── facebook_scraper3.py       ← Tier: Facebook posts fallback (RapidAPI scraper3)
│       ├── kp_queue.py                ← Tier: kp's local queue.db extraction cache (kp_queue subscription only)
│       └── rss.py                     ← Utility: fetch RSS/Atom XML (no parsing)
└── pyproject.toml
```

## Public API

Top-level entry points consumers should use:

```python
# Stores
from knowledge import store, session_store, user_store, research_store, vector_store

# Profile Card (canonical per-user memory, derived from facts)
from knowledge.user_store import get_profile_card, apply_profile_diff
from knowledge.profile_processor import regenerate_profile_card, schedule_regeneration, register_trace_id_provider
from knowledge.profile_vocab import PROFILE_ATTRIBUTES

# Fetch (single entry point, source-aware tier routing, auto-caches to raw_store)
from knowledge.fetcher import fetch_and_cache, is_arxiv_url, is_medium_url, source_key_for_url, tiers_for_url
from knowledge.fetcher.orchestrator import normalize_url

# Parsers — used by services/agent/subscriptions/
from knowledge.parsers import tldr, medium, rss_feed, youtube_playlist, the_batch, boring_cashcow
```

Consumers:
- **`services/agent/`** — every store, all parsers, `fetch_and_cache`
- **`packages/mcp/`** — `vector_store.search_*`, `store.get_content_by_id`, `session_store.get_session*`
- **`scripts/`** — `fetch_and_cache`, `store` upsert helpers (re-embed, backfill jobs)

## Fetcher tiers

`fetch_and_cache(url)` routes by content type and walks tiers in order, returning the first success and recording which tier won + how many attempts.

| Source | Tier order |
|---|---|
| YouTube URLs  | `youtube_captions` |
| Podcast audio | `groq_whisper` (ffmpeg-chunked if >25 MB) |
| arXiv URLs    | `arxiv` → `jina` |
| Medium URLs   | `jina` → `rapidapi` |
| PDF URLs      | `pdf` (pymupdf4llm; heavy PDFs route through kp's async pipeline) |
| Facebook URLs | `facebook_scraper_api4` → `facebook_scraper3` |
| Other URLs    | `jina` → `tavily` |

Subscription drilldowns can prepend extra tiers via `SourceHandler.prefix_tiers` — `kp_queue` items prepend `kp_queue_cache` to short-circuit when kp has already extracted the URL. See [`src/knowledge/fetcher/README.md`](src/knowledge/fetcher/README.md) for the tier contract.

State machine on each cached row:
- `scrape_status`: `pending → snippet_only → partial → full` (advances only, never regresses)
- `vector_status`: `pending → indexing → indexed → skip`
- `fetch_tier`: which tier won
- `fetch_attempts`: how many tries (escalation log)

Tiers gracefully skip when their API key is missing — set `JINA_API_KEY`, `TAVILY_API_KEY`, `RAPIDAPI_KEY` only for tiers you want available.

## Notable quirks

- **`ffmpeg` required** for podcast tier (audio chunking; without it, Groq Whisper would OOM on >25 MB MP3s).
- **YouTube SOCKS proxy** — cloud IPs are blocked from caption API. Set `YOUTUBE_PROXY_URL=socks5://<pi>:1080` to route via a residential proxy.
- **Content validator** rejects Cloudflare challenge pages, "member-only story" paywalls, and bodies <1000 chars — protects downstream embedding pipeline from junk.
- **Deterministic content IDs** — `source_key::identity` format keeps re-fetches idempotent across runs.
- **Vector chunking** — 800 tokens (~3200 chars) with 100-token overlap; embedding model `all-mpnet-base-v2` (768-dim).

## How to extend

**Add a new parser:**
1. Drop a module in `src/knowledge/parsers/`, returning `list[SubscriptionItemRef]` from `data_models.py`.
2. Mirror an existing parser's shape (`tldr.py` is the most thorough — handles shortlink resolution, dedup, nav-filtering).
3. Wire it from `services/agent/subscriptions/` (one fetcher per source type).
4. Add the subscription to `config/subscriptions.yaml`.

**Add a new fetcher tier:**
1. New module in `src/knowledge/fetcher/`. Return `FetchResult` (`content`, `title`, `author`, `content_date`, `error`).
2. Register in `orchestrator._TIER_FETCHERS` and in `core/config_loaders.KNOWN_TIERS`.
3. Tag with an `error` string on failure — the orchestrator emits an aggregated `all tiers failed for <url> — t1=…, t2=…` log line for diagnosis.

**Query content:**
- By URL/ID: `store.get_content_by_id()` / `store.get_content_by_url()`
- By semantic similarity: `vector_store.search_content()`
- Topic Card prompt provenance: `store.get_topic_card_generator_version(content_id)` returns the `generator_version` of the currently-valid Topic Card (or `None`). Used by the agent's per-turn policy write to snapshot which extraction prompt produced the card, so downstream analytics can join sessions back to prompt labels even after re-extraction closes the historical row.

**Track sessions (audit):**
- `session_store.create_session()` + `append_turn()` / `append_tool_call()` / `append_llm_event()` / `append_policy_log()`

**User memory (facts + canonical profile):**
- `user_store.add_fact()` / `update_fact()` / `remove_fact()` — automatically fire `schedule_regeneration()` so the canonical Profile Card stays in sync
- `user_store.get_profile_card()` — read the currently-valid Profile Card as `{attribute: value}`
- `user_store.is_profile_stale()` — cheap predicate the agent uses at session start to re-fire regen for UI-written facts the frontend can't regen on its own

## Data files managed

- `data/raw_store.db` — newsletters + contents + entities (back up regularly)
- `data/sessions.db` — voice transcripts + facts
- `data/research.db` — research panel state
- `data/chroma/` — ChromaDB vector indexes (rebuildable from `raw_store.db`)
