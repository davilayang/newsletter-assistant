# newsletter-agent

LiveKit voice agent. Reads Gmail Medium newsletters / podcasts / YouTube each morning, summarises, answers questions, takes notes. Entry point: `poe agent` (production) / `poe agent dev` (dev).

## What lives here

| Subsystem | Role |
|---|---|
| `agent.py` | `NewsletterAssistant` + `AgentServer` — LiveKit wiring, per-turn context injection, STT→LLM→TTS pipeline |
| `_import_guard.py` | `preimport_langchain_without_transformers()` — hides `transformers` while langchain's optional `GPT2TokenizerFast` import runs, so the worker never loads it; called from `agent.py` before any langchain-reaching import |
| `model_factory.py` | Builds the STT backend plus LLM/TTS fallback chains from `config/models.yaml`. The STT is returned bare, NOT in a FallbackAdapter — that adapter reports itself as the model/provider, which is what LiveKit stamps on the `user_turn` span, so wrapping a lone backend hides which STT ran. A backend declaring `reasoning_effort` uses the OpenAI Responses API (reasoning models cannot call tools on Chat Completions); others stay on Chat Completions, so the chain is mixed. |
| `articulation.py` | `ArticulationCoachTask` — multi-turn apply-coaching `AgentTask`; coach turn attribution (`resolve_event_agent`) |
| `memory/` | Session context, post-session summary generation; card composers live in `core.prompts.composers` |
| `subscriptions/` | Per-source-type fetchers (email, RSS, YouTube) |
| `tools/` | LLM-callable `@function_tool` declarations |
| `evaluators/run.py` | Post-session evaluator orchestrator → posts to Langfuse |
| `speech.py` | TTS text normalisation (loads `config/speech_replacements.yaml`) |
| `tracing.py` | Langfuse OTel integration — see [`docs/tracing.md`](docs/tracing.md) before editing or adding new LLM-call / per-turn observations. Registers four `core.llm` injection points at `init()`: observation sink, session-id provider, llm-event sink, core-llm-call sink (the last persists full input/output payloads to `sessions.db.core_llm_calls`). |
| `help.py` | Pre-rendered `/help` bypass — short-circuits the LLM |
| `stop.py` | Stop-bypass (stop/pause/wait/halt + whitelist) — deterministic intercept before the LLM |

## Voice stack

Configured via `config/models.yaml`; each step has a fallback chain.

```
STT:  OpenAI gpt-transcribe               — from config/models.yaml
LLM:  OpenAI gpt-5.6-luna (8s attempt) → Ollama gemma4:31b
TTS:  Kokoro (via Kokoros server at localhost:3000, streamed clause by clause as PCM) → OpenAI gpt-4o-mini-tts
VAD:  silero via livekit-local-inference (AgentSession's bundled default)
```

## Folder layout

```
services/agent/
├── README.md                          ← this file
├── src/agent/
│   ├── agent.py                       ← NewsletterAssistant + AgentServer
│   ├── _import_guard.py               ← preimport_langchain_without_transformers (keeps transformers out of worker imports)
│   ├── model_factory.py               ← build_agent_stt, build_agent_llm, build_agent_tts, build_coach_tts (LiveKit-shaped chains; sub-agent/classifier chains moved to core.llm)
│   ├── articulation.py                ← ArticulationCoachTask (apply-coaching AgentTask) + coach turn-attribution helpers
│   ├── speech.py                      ← TTS text normaliser
│   ├── tracing.py                     ← Langfuse OTel (module-level session state)
│   ├── help.py                        ← /help LLM bypass
│   ├── stop.py                        ← stop/pause/wait/halt LLM bypass
│   ├── memory/
│   │   ├── context.py                 ← build_chat_context, inject_per_turn, end_session (card composers moved to core.prompts.composers)
│   │   └── summarize.py               ← python -m agent.memory.summarize <session_id>
│   ├── subscriptions/
│   │   ├── __init__.py                ← re-exports make_subscription_content_id + SourceHandler registry
│   │   ├── from_email.py              ← Gmail → Medium, TLDR, The Batch, Boring Cash Cow
│   │   ├── from_rss.py                ← RSS/Atom → podcast episodes
│   │   ├── from_youtube.py            ← YouTube playlist Atom → video listings
│   │   ├── from_kp_queue.py           ← Notion Queue DB → kp_queue items (uses kp's queue.db cache)
│   │   ├── _handlers.py               ← SourceHandler Protocol + registry (prefix_tiers / extract_override / post_fetch hooks)
│   │   ├── registry.py                ← snapshot of core.config_loaders.load_subscriptions()
│   │   ├── _identity.py               ← make_subscription_content_id(source_key, url)
│   │   └── _pagination.py             ← shared header builder for paginated listings (binary "more available" / "this is all" signal, no page index)
│   ├── tools/                         ← LLM @function_tool registrations
│   │   ├── content.py                 ← fetch_user_content, ask_about_content, resume_last_piece (grounding primitives live in core.grounding — see the note below the tree)
│   │   ├── subscriptions.py           ← list/fetch_subscription[_item]
│   │   ├── knowledge.py               ← save_note, save_brief, recall
│   │   ├── profile.py                 ← update_profile (user facts)
│   │   ├── user_context.py            ← get_user_context (looks up the user's own Notion project page by name or alias) + `sync_user_context` / `start_user_context`: the session-start background sync of the Notion "Agent Context" data source into `user_model.db`; the tool is built per session and left out when Notion context is not configured
│   │   ├── coaching.py                ← start_apply_coaching (single door into ArticulationCoachTask; opens only on an explicit request to be coached or questioned)
│   │   └── _common.py                 ← shared helpers (extract_content, validate_url, wrap_untrusted); the `<extraction>` boundary join (`wrap_extraction`, `format_tool_result`) lives in `core.extraction_format` and is imported here, not defined here
│   └── evaluators/
│       └── run.py                     ← evaluate_session() orchestrator + Langfuse posting
│       (all versioned prompt families — `main_agent`, `session_summary`,
│        `articulation`, `ask_about_content` — live in `packages/core/src/core/prompts/`
│        and are loaded via `core.prompts.get_prompt(family, label)`. Active labels:
│        `MAIN_AGENT_PROMPT_LABEL` (default `v11`),
│        `SESSION_SUMMARY_PROMPT_LABEL` (default `v1`),
│        `ARTICULATION_COACH_PROMPT_LABEL` (default `coach_v1`),
│        `ASK_ABOUT_CONTENT_PROMPT_LABEL` (default `v3`).)
└── pyproject.toml
```

## Config surface

| File | Knob |
|---|---|
| `config/models.yaml`            | STT backend; LLM + TTS chains (primary, fallback, sub_agent); `coach_voice` overrides the apply-coaching TTS voice only |
| `config/speech_replacements.yaml` | TTS regex rules (markdown stripping, acronyms, currency) |
| `config/relations.yaml`         | Profile-fact taxonomy (valid keys for `update_profile`) |
| `config/help.yaml`              | `/help` text + trigger phrases |
| `config/subscriptions.yaml`     | Subscription registry (label, type, source-specific args) |
| `eval.session_scores.registry`  | Single-source score list for Langfuse posting (run.py posts against it) |

Env vars (most-load-bearing): `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `GROQ_API_KEY`, `OPENAI_API_KEY`, `OLLAMA_API_KEY`. See `packages/core/src/core/config.py` for the full set.

## Cross-package dependencies

- **`core`** — `config_loaders` (load_models, load_subscriptions, load_speech_replacements), `config.settings`, `gmail.client`, `notes`, `briefs`, `relations`
- **`knowledge`** — `session_store`, `user_store`, `vector_store`, `store`, all parsers, `fetcher.fetch_and_cache`
- **`eval`** — all post-session evaluator functions (imported via `from eval import …` in `evaluators/run.py`)
- **`livekit.agents`** — Agent, AgentSession, function_tool decorator, ChatContext

## How to extend

**Add a new LLM tool:**
1. New file in `tools/` (or extend an existing domain file).
2. Decorate the function with `@function_tool()`; signature must be JSON-schema-friendly.
3. Add it to `_ALL_TOOLS` in `agent.py` so it gets registered with the AgentSession.

**Add a new subscription source type:**
1. Implement the fetcher in `subscriptions/from_<type>.py` — list items + per-item fetch.
2. Register a `SourceHandler` in `subscriptions/_handlers.py` to keep `tools/subscriptions.py` type-agnostic. Hooks: `prefix_tiers(url)` to prepend tiers (e.g. `kp_queue_cache`), `extract_override(url, content)` to short-circuit extraction with prepared markdown, `post_fetch(url)` for source-specific side effects.
3. Add the new `type:` value to `config/subscriptions.yaml` entries (validated via the discriminated-union shape in `core.config_loaders`).

**Swap LLM or TTS provider:**
- Edit `config/models.yaml` keys (provider, model, base_url, attempt_timeout). `model_factory.py` handles dispatch.

**Add a new post-session evaluator:**
- Module goes in `packages/eval/src/eval/session_scores/` (see `packages/eval/README.md`). Wire it into `services/agent/src/agent/evaluators/run.py` for Langfuse posting.

## Notable quirks

- **Prompt-caching contract** — `build_chat_context()` runs once per session; `inject_per_turn()` only *appends* system messages so OpenAI's prompt-prefix cache stays warm.
- **Per-turn injection** — `inject_context_for_turn` (renamed from `inject_lens_for_turn` in v0.31.0) calls `inject_per_turn`, which injects Topic Card + Profile Card only. The lens system was deleted in v0.31.0; `MEMORY_LENS_ENABLED=false` had already been set in production for an extended period, so the removal carried zero behavioural delta.
- **Topic Card injection is gated off by default** — `inject_per_turn` only loads the Topic Card when `content_id` is set AND the `inject_topic_card` Settings field (default `False`) is on; otherwise it feeds an empty card downstream, same as having no `content_id`. A card-ablation eval (run while `ask_about_content` still had an in-tool verify/hedge/refuse gate, since removed in favour of the always-on observe-only shape) found the per-turn system-role Topic Card suppressed `ask_about_content`'s retrieval via authority inversion — the system-role card outranked the no-authority tool-source content. The finding still holds regardless of that gate's removal (it's about message-role authority, not the gate), so the injection stays off pending a reshaped, lower-authority version.
- **Profile Card injection** — `inject_per_turn` reads `user_store.get_profile_card()` each turn. When the canonical card is populated it injects a "User profile:" block. When the card is empty (new users, first session) no profile block is injected (`profile_source="none"`). The card is maintained automatically by `profile_processor.schedule_regeneration()`, fired from every `user_store.add/update/remove_fact` write.
- **Module-level state in `tracing.py`** — session-scoped but global. Not safe if a single worker is ever asked to multiplex sessions.
- **`/help` bypass** — pre-rendered outside the LLM. Must `raise StopResponse()` from `on_user_turn_completed` to actually skip generation.
- **Stop bypass** — control events (`stop` / `pause` / `wait` / `halt` / `shh` / `quiet` / `hold on` / `be quiet` / `stop talking` / `stop please` / `stop now` / `one moment`) handled deterministically by `_try_stop_bypass` before the LLM. Whitelist + ≤3-word cap, no substring match (kills false positives like "I want to stop using this feature"). Interrupts current TTS via `session.interrupt()` then says a short ack ("Okay."). Same `StopResponse()` / early-return pattern as `/help`. Triggers live in `config/stop.yaml`.
- **Typed-text path is separate from voice** — both share `inject_context_for_turn()` but reach it through different LiveKit callbacks; both respect `/help` and stop bypasses.
- **`set_active_content_id` fires at extraction start** — in `tools/_common.py:extract_content`, `set_active_content_id` is called *before* the extraction request. This means an immediate user follow-up mid-extraction still sees the correct `content_id` even though the Topic Card hasn't been persisted yet (the raw content is already in SQLite; only `topic_attrs` lags).
- **Extraction runs in knowledge-pipeline, not here** — `extract_content` posts to kp's `/v1/extract` (via `knowledge.fetcher.extract_client`) asking for the narrative, topic card and follow-ups in one request. kp owns the prompts and reports which label it ran, so NA records provenance from the response rather than from local config. A partial batch arrives as a 200 with named per-task errors; a missing narrative falls back to raw content and deliberately drops its siblings, since persisting a topic card for a turn the user heard raw content on would leave the corpus claiming an extraction that never reached them. Because the request bypasses `core.llm`'s telemetry chokepoint, `_record_extraction_calls` writes the `core_llm_calls` rows explicitly — `eval.session_replays` looks its canned tool results up by those `extract_<task>` caller names.
- **Sub-call isolation** — `core.llm.call()` / `core.llm.call_structured()` never touch the main ChatContext. Used by `tools/content.py` (`ask_about_content`'s answer call, always structured), `memory/summarize.py` (post-session summary), and `knowledge.profile_processor` (canonical Profile Card regen).
- **`ask_about_content` is always observe-only, never a gate** — the sub-agent answers via `call_structured` against `core.grounding.ContentAnswer` (a rendered narrative plus statements citing numbered source-text units built by `core.grounding.build_citable_units`). The whole grounding substrate — that schema, `build_citable_units`, `compose_answer_instruction`, `answer_stats` — lives in `packages/core/src/core/grounding.py` rather than under `agent/`, so the offline eval harnesses score the same functions production runs. Only the narrative is spoken to the user; the tool never hedges or refuses based on citation quality. `answer_stats` computes per-call structural stats (citation coverage, uncited/dangling statement counts) and buffers them via `tracing.buffer_answer_stats`; `evaluators/run.py` drains the buffer at session end into four Langfuse scores (`answer_coverage`, `answer_uncited_rate`, `answer_dangling_rate`, `answer_statement_count`) — telemetry for dashboards, not a live safety check. (`answer_statement_count` was `answer_claim_count` until 2026-08-24; a Langfuse score name is a timeseries identity, so its history sits under the old name and the two series do not join.)
- **`initialize_process_timeout=30.0`** on `AgentServer` (livekit's default is 10.0) — prod init measured 9.7s and was respawn-looping past the default; the `_import_guard` module-import saving above takes ~0.4s off it (0.94s guarded vs 1.34s unguarded for `import agent.agent`).
- **`policy_log` is a frozen replay table** — `sessions.db.policy_log` was written by the now-removed per-turn response-policy injection path. The table is retained for historical session replay and analytics joins; no production code writes to it any longer.
