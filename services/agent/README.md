# newsletter-agent

LiveKit voice agent. Reads Gmail Medium newsletters / podcasts / YouTube each morning, summarises, answers questions, takes notes. Entry point: `poe agent` (production) / `poe agent dev` (dev).

## What lives here

| Subsystem | Role |
|---|---|
| `agent.py` | `NewsletterAssistant` + `AgentServer` — LiveKit wiring, per-turn lens injection, STT→LLM→TTS pipeline |
| `model_factory.py` | Builds LLM/TTS fallback chains from `config/models.yaml` |
| `memory/` | Session context, lenses, post-session summary generation |
| `subscriptions/` | Per-source-type fetchers (email, RSS, YouTube) |
| `tools/` | LLM-callable `@function_tool` declarations |
| `evaluators/run.py` | Post-session evaluator orchestrator → posts to Langfuse |
| `prompts/` | Jinja2 + plain-text prompts for main agent, single-turn callers, summary |
| `speech.py` | TTS text normalisation (loads `config/speech_replacements.yaml`) |
| `tracing.py` | Langfuse OTel integration — see [`docs/tracing.md`](docs/tracing.md) before editing or adding new LLM-call / per-turn observations. Registers `core.llm` injection points (observation sink, session-id provider, llm-event sink) at `init()`. |
| `help.py` | Pre-rendered `/help` bypass — short-circuits the LLM |

## Voice stack

Configured via `config/models.yaml`; each step has a fallback chain.

```
STT:  Groq Whisper (whisper-large-v3-turbo)        — hardcoded in agent.py
LLM:  OpenAI gpt-4.1-mini (5s attempt)  → Ollama qwen3.5:cloud
TTS:  Kokoro (via Kokoros server at localhost:3000) → OpenAI gpt-4o-mini-tts
VAD:  silero (prewarmed at process startup)
```

## Folder layout

```
services/agent/
├── README.md                          ← this file
├── src/agent/
│   ├── agent.py                       ← NewsletterAssistant + AgentServer
│   ├── model_factory.py               ← build_agent_llm, build_agent_tts (LiveKit-shaped chains; sub-agent/classifier chains moved to core.llm)
│   ├── speech.py                      ← TTS text normaliser
│   ├── tracing.py                     ← Langfuse OTel (module-level session state)
│   ├── help.py                        ← /help LLM bypass
│   ├── memory/
│   │   ├── context.py                 ← build_chat_context, inject_per_turn, end_session, compose_profile_card_message
│   │   ├── lenses.py                  ← Lens loader (config/lenses.yaml)
│   │   ├── summarize.py               ← python -m agent.memory.summarize <session_id>
│   │   └── connections.py             ← content-to-content retrieval (Phase 1.5)
│   ├── subscriptions/
│   │   ├── from_email.py              ← Gmail → Medium, TLDR, The Batch, Boring Cash Cow
│   │   ├── from_rss.py                ← RSS/Atom → podcast episodes
│   │   ├── from_youtube.py            ← YouTube playlist Atom → video listings
│   │   ├── registry.py                ← snapshot of core.registry.load_subscriptions()
│   │   └── _identity.py               ← make_subscription_content_id(source_key, url)
│   ├── tools/                         ← LLM @function_tool registrations
│   │   ├── content.py                 ← fetch_user_content, ask_about_content
│   │   ├── subscriptions.py           ← list/fetch_subscription[_item]
│   │   ├── knowledge.py               ← save_note, index_content, recall
│   │   ├── profile.py                 ← update_profile (user facts)
│   │   └── _common.py                 ← shared helpers (extract_content, validate_url, wrap_untrusted)
│   ├── evaluators/
│   │   └── run.py                     ← evaluate_session() orchestrator + Langfuse posting
│   └── prompts/
│       ├── main_agent/                ← versioned system prompts (`v1.md`, …); active label via `MAIN_AGENT_PROMPT_LABEL` env (default `v1`); hashed for session recording
│       └── session_summary.txt        ← post-session summary prompt
│       (sub-agent extraction prompt lives in `packages/core/src/core/extraction_prompts/`;
│        production label is selected via `EXTRACTION_PROMPT_LABEL` env, default `v3`)
└── pyproject.toml
```

## Config surface

| File | Knob |
|---|---|
| `config/models.yaml`            | LLM + TTS chains (primary, fallback, sub_agent) |
| `config/speech_replacements.yaml` | TTS regex rules (markdown stripping, acronyms, currency) |
| `config/lenses.yaml`            | Lens definitions (name, instruction, triggers, relation_filter) |
| `config/relations.yaml`         | Profile-fact taxonomy (valid keys for `update_profile` + `relation_filter` references in lenses) |
| `config/help.yaml`              | `/help` text + trigger phrases |
| `config/subscriptions.yaml`     | Subscription registry (label, type, source-specific args) |
| `config/langfuse_scores.yaml`   | Score config IDs for Langfuse posting (must match evaluator names) |

Env vars (most-load-bearing): `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `GROQ_API_KEY`, `OPENAI_API_KEY`, `OLLAMA_API_KEY`. See `packages/core/src/core/config.py` for the full set.

## Cross-package dependencies

- **`core`** — `registry` (load_models, load_subscriptions, load_speech_replacements), `config.settings`, `gmail.client`, `notes`, `relations`
- **`knowledge`** — `session_store`, `user_store`, `vector_store`, `store`, all parsers, `fetcher.fetch_and_cache`
- **`eval`** — all post-session evaluator functions (imported via `from eval import …` in `evaluators/run.py`)
- **`livekit.agents`** — Agent, AgentSession, function_tool decorator, ChatContext

## How to extend

**Add a new LLM tool:**
1. New file in `tools/` (or extend an existing domain file).
2. Decorate the function with `@function_tool()`; signature must be JSON-schema-friendly.
3. Add it to `_ALL_TOOLS` in `agent.py` so it gets registered with the AgentSession.

**Add a new subscription source type:**
1. Implement the fetcher in `subscriptions/from_<type>.py` — list episodes + fetch one item.
2. Wire it into the dispatch in `tools/subscriptions.py`.
3. Add the new `type:` value to `config/subscriptions.yaml` entries.

**Swap LLM or TTS provider:**
- Edit `config/models.yaml` keys (provider, model, base_url, attempt_timeout). `model_factory.py` handles dispatch.

**Add a new post-session evaluator:**
- Module goes in `packages/eval/src/eval/post_session/` (see `packages/eval/README.md`). Wire it into `services/agent/src/agent/evaluators/run.py` for Langfuse posting.

## Notable quirks

- **Prompt-caching contract** — `build_chat_context()` runs once per session; `inject_per_turn()` only *appends* system messages so OpenAI's prompt-prefix cache stays warm.
- **Profile Card injection** — `inject_per_turn` reads `user_store.get_profile_card()` each turn. When the canonical card is populated it injects a "User profile:" block ahead of the lens message and skips raw-fact lookup. When the card is empty (new users, first session) it falls back to raw-facts lens injection. The card is maintained automatically by `profile_processor.schedule_regeneration()`, fired from every `user_store.add/update/remove_fact` write.
- **Module-level state in `tracing.py`** — session-scoped but global. Not safe if a single worker is ever asked to multiplex sessions.
- **Lens injection fail-soft** — memory bugs never break conversation; turn counter advances in a `finally` block.
- **`/help` bypass** — pre-rendered outside the LLM. Must `raise StopResponse()` from `on_user_turn_completed` to actually skip generation.
- **Typed-text path is separate from voice** — both share `inject_lens_for_turn()` but reach it through different LiveKit callbacks; both respect `/help` bypass.
- **Sub-call isolation** — `core.llm.call()` / `core.llm.call_structured()` never touch the main ChatContext. Used by `tools/content.py` (extraction), `tools/_common.py` (extract_content), `memory/summarize.py` (post-session summary), `memory/intent_classifier.py` (per-turn intent, via `call_structured` with `IntentLabel` schema), and `knowledge.profile_processor` (canonical Profile Card regen).
