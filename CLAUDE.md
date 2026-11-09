# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

@/Users/cyyang/GitHub/data-context-builder/documents/knowledge-os/framing.md

@/Users/cyyang/GitHub/data-context-builder/documents/knowledge-os/trajectories/newsletter-assistant.md

Two `@`-imports above (both into the personal-knowledge-OS hub):

- **OS-wide framing (canonical):** `~/GitHub/data-context-builder/documents/knowledge-os/framing.md`
  — system overview, exit ramps, thinking-partner front door, decision
  rubric. Shared across both repos in the personal-knowledge-OS. Edit
  there when the OS-wide concept evolves.
- **This repo's per-repo trajectory:** `~/GitHub/data-context-builder/documents/knowledge-os/trajectories/newsletter-assistant.md`
  — newsletter-assistant's role, current journey state ("working today"
  / "aspirational" / "in flight" / etc.), highest-leverage open gaps,
  pointers to subsystem-specific design docs. Edit there when this
  repo's status changes — trajectory PRs land in the hub, derived from
  this repo's `CHANGELOG.md`.

For the OS-wide system architecture (data flow, cross-repo split,
depth-signal taxonomy, architectural rules, compounding loop, wave
sequencing across repos): see
`~/GitHub/data-context-builder/documents/knowledge-os/architecture.md`.
Loaded on demand, not auto-imported.

For the shape of an artefact `knowledge-pipeline` produces and this repo
consumes — the sections, their completeness guarantees, and each side's
obligations: see
`~/GitHub/data-context-builder/documents/knowledge-os/contracts/`, in the shared
hub repo `davilayang/data-context-builder` (the same hub as `framing.md` and
`architecture.md` above; on GitHub at path
`documents/knowledge-os/contracts/`). Read the relevant contract before changing
either end. Loaded on demand, not auto-imported.

## Decision rubric for future work

When evaluating a PR, feature, prompt change, or architectural decision, ask:

1. **Does it move us toward thinking-partner depth?** (vs. polishing the
   already-working summary/Q&A layer — bias toward closing the gap)
2. **Does it serve at least one exit ramp?** (Application via the external
   agentic-CLI hand-off OR retention via wiki/notes/vector)
3. **Does it strengthen the second brain over time?** (Entity wikis, vector
   store quality, structured notes, cross-content links)
4. **Is it voice-shaped where it should be?** (Don't add screen-only features
   when voice is the primary interface for that flow)

Work that doesn't pass any of these probably isn't worth doing right now. Work
that strengthens an underbuilt, aspirational, or in-flight piece (per the
trajectory above) beats work that polishes the already-working layer.

## Second opinions on non-trivial decisions

Before locking in an architecture choice, schema change, framework / library pick, prompt overhaul, or refactor with non-obvious tradeoffs, invoke an advisor agent — don't ship the recommendation on a single model's read.

- **`codex-advisor` is the default — reach for it first.** Bounded critique of a specific design, snippet, or plan; returns one tight judgment. Codex runs in a read-only sandbox the CLI itself enforces, so it is also the only choice when the read-only floor actually matters.
- **`agy-advisor` is the exception, and is rationed.** Open-ended exploration, or when current web context matters ("is X still considered best practice?", "what are people doing with Y now?"). It drives `agy`, the Antigravity CLI. Two reasons not to reach for it by habit: its quota is materially smaller than Codex's, and it has no enforced sandbox — `agy`'s print mode exposes no granular sandbox setting, so its read-only behaviour is prompt convention rather than a floor.

Pass absolute file paths in the prompt — both agents read files themselves; no need to paste contents. Surface the response verbatim to the user before acting on it; do **not** filter or paraphrase the second opinion away.

Both agents live under `.claude/agents/` and are symlinked from `~/GitHub/data-context-builder/claude-agents/`.

## Changelog

See [`CHANGELOG.md`](CHANGELOG.md) for release history and feature inventory. Each PR should add its entry under `[Unreleased]`.

## Documentation conventions

`ai-plannings/`, `ai-findings/`, and `docs/superpowers/` are **gitignored** — local-only scratch space for planning docs, field-test findings, ad-hoc investigations, and brainstorm/spec/plan artefacts produced by the `superpowers` skills. They don't exist on a fresh clone, on GitHub, or for any other contributor.

Anything written into a **tracked** file (code comment, docstring, README, CHANGELOG entry, prompt design-notes header, plan reference) must be self-contained without those docs. Specifically:

1. **No links or path references to `ai-plannings/...`, `ai-findings/...`, or `docs/superpowers/...`** in tracked content. They'll render as broken links on GitHub and dead refs in a fresh clone.
2. **No orphan tags** like `F14` / `F8` / `§5.2` that only make sense alongside the planning doc. Describe what the thing actually is or does. `"F14 — drop the content-type echo"` → `"Drop the redundant Content-type echo (the caller already supplies the value via a routing tag, nothing downstream reads it)."`
3. **Cite empirical evidence inline where evidence belongs: CHANGELOG entries, commit messages and prompt design-notes headers.** `"Baseline A/B at N=6 returned 3 ties + 1 inconsistent — evidence the proxy rubric flattens close pairs"` beats `"underperformed in testing"`. Code comments, docstrings and fixture descriptions follow item 5 instead.
4. **CHANGELOG entries can reference release numbers and tracked files** (anything in git is fair game), just not the gitignored doc paths above.
5. **Code comments, docstrings and fixture descriptions state what holds now, never what happened.** Say what the thing does, the constraint a future edit would otherwise break, and why that constraint holds. How it was found, what it replaced, when it was red and when it was fixed go in the CHANGELOG entry and the commit message. Test: if the sentence would still be needed after forgetting every past event, with the code unchanged, it stays in the file; otherwise it moves out.
   - Stays: a live trap in how something works ("matching is substring, so a bare `saved` also rejects *I haven't saved anything*"), and a past number that stops a wrong edit (`"vague apply-intent fired 0 of 57, deliberately not probed"`).
   - Moves out: `"red in every gate run from 2026-09-29 to 2026-10-19"` and `"consolidated 2026-09-10 from four files"` go to the CHANGELOG or git. A measurement backing a setting goes to the Eval Runs database, and the file states the decision only.
   - Eval fixtures have the detailed version of this rule in `packages/eval/STYLEGUIDE.md` §10. Prompt design-notes headers under `packages/core/src/core/prompts/` are exempt: holding measurements and rejected variants is their job.

The gitignored docs are useful working memory while you draft a change — they're just not the reference of record once anything ships.

## Git Workflow

All changes must go through feature branches and pull requests — never commit directly to main. Main carries **no branch-protection rule**: required status checks need GitHub Pro on a private repo, and this one is on a plan without it (the rulesets API answers `403 Upgrade to GitHub Pro or make this repository public`). Nothing at GitHub will stop a direct push or a merge over a red check; the convention is yours to keep.

### CI

`.github/workflows/ci.yml` runs `uv run poe check` — black, ruff, mypy, and the pytest suite minus the eval markers — on every pull request and every push to main. It needs no secrets. Per the paragraph above it cannot block a merge, so a failure is a visible ✗ on the PR that you have to actually read.

Three checks are deliberately absent. The eval merge gates below call a live LLM endpoint and need `EVAL_API_KEY` on the runner. `poe test-tracing-e2e` writes to Langfuse Cloud and needs the `LANGFUSE_*` keys. And `poe schema-check` silently skips any DB file that is absent, so on a runner — which has no `data/*.db` — it would report OK having compared nothing.

### Prompt-change merge gate

Any PR that changes an agent-facing prompt — `packages/core/src/core/prompts/main_agent/*`, `ask_about_content/*`, `articulation/*`, `session_summary/*` — must run the full offline eval suite (`uv run poe test-turn-decisions-all`) and **must not merge on a red result the change caused**. A prompt edit that regresses a probe, or fails a probe guarding the behaviour it touches, is merge-blocking; fix the prompt or, if the probe itself is stale/wrong for the new behaviour, fix the probe in the same PR and say why. Note the `-all`: a plain `test-turn-decisions` skips every probe at `gate_state: on_request`, which is correct for a routine PR and wrong for one that moves a prompt — those probes exist precisely to be checked when the rules they guard change. This is enforced by review discipline today, not CI — so "all pass" is a forward goal and until then the bar is **no new red from your change**. Two things stop a plain pass/fail working: `turn_decisions` reports roughly one spurious red per full run even on an unchanged baseline (issue #504), so a red needs re-running before it is believed; and the comparison that matters is against the merge base, not against zero. Wiring this into CI (run the suite on PRs touching prompt paths, block on regression) is the real-enforcement upgrade once the baseline goes green and `.env.eval` secrets are available to the runner.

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
| `newsletter-eval` | `packages/eval` | Eval harness — 4 workflow categories: `session_scores` runtime scorers, `merge_gates` (`turn_decisions`, `answer_faithfulness`) pre-merge regression floors, `grader_validation` (`verifier`, `statement_faithfulness`, `merge_gate_judge`) grader-vs-human calibration, `session_replays` session forensics |
| `newsletter-mcp` | `packages/mcp` | MCP server exposing corpus + voice memory to Claude Code |
| `newsletter-agent` | `services/agent` | LiveKit voice agent |
| `newsletter-frontend` | `services/frontend` | NiceGUI web UI |

## Common Commands (via `poe`)

```bash
uv run poe check         # Run all checks: fmt, lint, mypy, tests
uv run poe test          # Run non-eval tests in parallel, with every API key blanked so no test makes a live call
uv run poe fmt-fix       # Auto-fix formatting with black
uv run poe lint-fix      # Auto-fix linting with ruff
uv run poe fix           # Auto-fix formatting + linting
uv run poe mypy          # Type-check with mypy
uv run poe schema-check  # Verify docs/schema/*.dbml hasn't drifted from live data/*.db
```

Run a single test file:
```bash
uv run pytest tests/path/to/test_foo.py -v
```

## Evaluation

See [`packages/eval/README.md`](packages/eval/README.md) for the cross-category index — the four current workflow categories: `session_scores` (runtime scorers, posted to Langfuse), `merge_gates` (pre-merge regression floors — `turn_decisions` declarative LLM-direct probes, `answer_faithfulness`), `grader_validation` (grader-vs-human calibration — `verifier` offline baseline harness for the grounding-verifier lexical check (`ask_about_content` is observe-only, so nothing live gates on it), `statement_faithfulness`, `merge_gate_judge` scoring Jev and Claude against human labels on the merge gate's judge questions), `session_replays` (session forensics) — each have their own per-category README. Use [`packages/eval/src/eval/session_replays/README.md`](packages/eval/src/eval/session_replays/README.md) when iterating on prompts / policy / intent against recorded production sessions.

Quick start:
```bash
uv run poe test-turn-decisions                         # Run all turn_decisions evals except gate_state: on_request probes
uv run poe test-turn-decisions-one stt                 # Run by name (substring match)
uv run poe test-turn-decisions-all                     # Run every probe including gate_state: on_request — required before freezing a prompt, and on any PR touching a prompt
uv run poe test-verifier                          # Offline baseline harness for the ask_about_content grounding-verifier lexical check — reports precision/recall, no live gate (ask_about_content is observe-only; needs .env.eval + a corpus.db with the fixture content_ids)
uv run poe test-answer-faithfulness               # Regression floor for the shipped ask_about_content answer shape — asserts deterministic axes (cite-leak, index-correctness) vs baseline.json; full acceptable gate is a hand-run jury pass (needs .env.eval)
uv run poe test-tracing-e2e                       # Write every tracing surface (turn traces, sub-agent calls, answer statements, LiveKit spans, session + eval scores) to Langfuse Cloud under environment `e2e` and read it back over REST — run after any Langfuse SDK or OpenTelemetry bump; the unit tests mock the SDK and cannot see a write that never arrives (needs LANGFUSE_* keys in .env.eval)
uv run poe ledger                                 # Regenerate packages/eval/src/eval/merge_gates/ledger.yaml — which main_agent prompt rule each probe guards; committed, diffed by tests/eval/test_probe_ledger.py
uv run python scripts/compare_eval.py results/a.json results/b.json  # Compare models
```

**Requires:** `.env.eval` with `EVAL_API_KEY` (see `.env.eval.example`) — used by the LLM-judge path. The model, API surface and reasoning effort the probes run against come from `config/models.yaml`, the same file production reads, so a backend change moves the evals with it. `.env.eval` also accepts `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`, and `LANGFUSE_TRACING_ENVIRONMENT` to trace every gate-run task (`test-turn-decisions`, `-all`, `-one`) to Langfuse (one session per run, one trace per probe, a `gate_pass` score on each) — optional, and a missing key just leaves the run untraced rather than failing it. `JEV_API_KEY` (TypeSafe) is needed only when `judges.merge_gates.mode` (or `EVAL_JUDGE_MODE`) is `cascade`, and for the `merge_gate_judge` calibration.

**Long-term result storage.** Headline eval / benchmark / calibration results (a κ, a recall/precision, a decision number that picked an arm or cleared a gate) are recorded to the Notion **"Knowledge OS — Eval Runs"** database (data-source `38fd130d-6131-8064-bc5a-000b445a05ff`) for cross-session, cross-repo history — one row per `(Benchmark, Metric, Value)` with `N`, `Model`, `Code rev`, `Run date`, and self-contained `Notes` (numbers a fresh reader can interpret without the run). `results/*.json` is gitignored scratch, not the record of record. Surface the candidate rows and confirm before writing — same surface-then-confirm rule as the Decisions DB.

## Entry Points (via `poe`)

```bash
uv run poe agent               # Run voice agent (console mode, loads .env)
uv run poe agent dev           # Run voice agent in dev mode
uv run poe frontend            # Run NiceGUI UI at http://127.0.0.1:8080 (loads .env)
uv run poe jupyter             # Launch JupyterLab on port 8888 (notebooks extra; auth via JUPYTER_SERVER_TOKEN)
uv run poe nb-sync <file.py>   # Sync an edited .py paired script back to its .ipynb (jupytext --sync)
uv run poe nb-run <in.ipynb> <out.ipynb> [papermill args]  # Parameterised notebook run (papermill, newsletter-eval kernel)
uv run poe mcp-inspector       # Launch MCP Inspector (browser UI) to probe local/Tailnet MCP servers — requires Node (npx)
```

## Datasette (DB Browser + JSON API)

Datasette serves `corpus.db`, `sessions.db`, `user_model.db`, and (RO-mounted from the sibling kp checkout via `SIBLING_DATA_DIR`) `queue.db`, `wiki.db`, and `fetches.db` via web UI and JSON API on port 8081.

```bash
# Local: start via Docker
docker compose --profile tools up datasette

# Remote (Tailscale): https://<vm-tailnet-host>/databases
# (Datasette is mounted under the /databases/ prefix — `base_url` is set in
# docker-compose.yml so generated links stay under that path. Path routing
# is done by Caddy — see config/Caddyfile.)

# Remote (fallback): SSH tunnel to server's Datasette
uv run poe tunnel datasette
```

Dashboards (defined in `config/datasette-metadata.yaml`; paths shown with the `/databases/` Caddy-mount prefix that docker-compose sets via `--setting base_url /databases/`):
- **`/databases/-/dashboards/product-review`** — weekly executive summary (used / useful / healthy / maintained). Date-range + source filters.
- **`/databases/-/dashboards/content-health`** — ingestion silent-rot detector: per-source freshness, retry, and failure signals (corpus only).
- **`/databases/-/dashboards/content-engagement`** — did-I-actually-read-what-I-fetched view: ask / save / recall volumes plus content × usage juxtaposition.
- **`/databases/-/dashboards/frontdoor-health`** — substrate-health monitor for Topic Card + Response Policy; mirrors `uv run poe check-frontdoor-health`.

JSON API endpoints (once running at `http://localhost:8083/databases`, e.g. `http://localhost:8083/databases/-/databases.json`):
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
      client.py           # OAuth 2.0 auth flow + Gmail service client; non-interactive auth raises GmailAuthRevoked instead of opening a browser
      ops.py              # list_messages, get_message_content, get_message_html_body (headless: interactive=False, dead token raises GmailAuthRevoked)
    notes.py              # Per-note markdown writer → data/notes/<date>_<slug>-<shortid>.md (YAML frontmatter + body); one file per note, deterministic shortid (sha256(title|session_id|date|body)[:6]); the frontmatter repeats the filename stem as `note_id`, and a note whose header `note_id` differs from its stem, or whose header is not valid YAML, not a mapping, or carries a field of the wrong type, is skipped as malformed
    briefs.py             # File-based brief store — save_brief, read_brief, list_briefs, count_briefs; BriefRow; writes to data/briefs/<date>_<slug>-<first 8 chars of brief_id>.md; the id is the uuid7 `brief_id` in the YAML frontmatter, not the filename
    extraction/           # Pydantic schemas for the extraction payload NA validates kp's response against — TopicCard, Followups, ExtractionPayload; cross-repo contract mirrored in knowledge-pipeline (changes must land in lockstep)
      schemas.py
    grounding_format.py   # format_numbered_source(units) — single-writer for the `[i] unit` numbered-citable-source join, shared by the ask_about_content prod path (agent/tools/content.py) and the grounding eval runners (packages/eval/src/eval/merge_gates/answer_faithfulness, grader_validation/verifier, grader_validation/statement_faithfulness) so prod and eval never drift on citation-index formatting
    prompts/              # Versioned prompt families + shared composer/assembly primitives — main_agent/, session_summary/, articulation/, ask_about_content/ subdirs (each holds <label>.md files; loader: `get_prompt(family, label)` returns the model-facing body, `prompt_path(family, label)` the backing file for readers needing the raw text with its `<!-- policy_id: ... -->` anchors; both resolve `label="current"` to that family's active Settings label); composers.py (Topic Card / Profile Card / Response Policy compose_*_message + select_response_policy); assembly.py (build_session_prefix, compose_per_turn_messages, compose_policy_injection, compose_per_turn_block_canonical, assemble_full_context — the eval-side assembly; its per-turn card arguments are experimental inputs, not production behaviour); see packages/core/src/core/prompts/README.md
    llm/                  # Single-turn LLM calls outside main ChatContext — call() + call_structured(schema=); chain factories + telemetry injection points (langchain-shaped)
    config_loaders.py     # Cached YAML loaders — subscriptions, models, quick_replies, speech_replacements
    judges.py             # Judge registry — resolve_judge(role) reads the `judges:` block of config/models.yaml (roles: merge_gates, grader_validation, session_scores; providers: openai, anthropic, typesafe). A role may be an ordered `judges` list: it resolves to its last judge, `role.first` to its first, and the last must be a text judge (openai/anthropic) with no `thresholds` while every earlier one needs `thresholds` with 0 <= fail < pass <= 1. It REFUSES when any listed judge resolves to the same model as `primary` or `sub_agent_primary` (a model favours its own output). Lives in core, not eval, because core.verification's runtime scorers need it and core must never import eval; EVAL_JUDGE_MODEL overrides for ad-hoc runs (a list's last judge only) and the guard still applies
    relations.py          # Relation taxonomy loader (reads config/relations.yaml)

  knowledge/src/knowledge/  # Scraping, parsing, stores — see packages/knowledge/README.md for the full layout
    parsers/              # Newsletter / feed / playlist parsers (medium, tldr, the_batch, boring_cashcow, rss_feed, youtube_playlist)
    fetcher/              # fetch_and_cache() — dispatch to kp's fetcher service; extract_client.py wraps its /v1/extract endpoint
    store.py              # corpus.db — newsletters + contents + entities (writes owned by knowledge-pipeline; read side ships in Wave 3)
    session_store.py      # sessions.db — voice transcripts + per-turn audit
    user_store.py         # user_model.db — facts + profile_attrs (durable user model, never pruned)
    vector_store.py       # Read-only consumer of the shared knowledge-pipeline Chroma (HttpClient); embeds queries with OpenAI text-embedding-3-small and passes query_embeddings= — no local writes. search() (SearchResult) + enrich_articles() + search_wiki() (WikiHit — kp's `wiki` collection of entity summaries; get_collection, no side-effect create), for the frontend sidebar, MCP's neighbors query and corpus-stats, and the frontend's wiki hints; voice recall and MCP search_knowledge do not use it
    searcher_client.py    # HTTP client for kp's searcher `POST /v1/search` (hub search contract v2) — voice recall and MCP search_knowledge's only search path; raises SearchBusy on a 429 and SearchUnavailable on any other unusable reply, so a failure is never read as nothing found
    wiki_pages.py         # Read-only adapter over kp's synthesized entity wiki on the RO /kp-data mount — fetch_entity(entity_id) reads _index/resolve.json (entity_id→file, schema_version) + rendered .md frontmatter → WikiPage (vetted summary + related-title tie-backs; raw prose body deliberately unused). Never touches wiki.db; degrades to None (never raises) on missing/old-format/pruned/malformed input. Backs MCP's `kos://piece/wiki/{id}` and the frontend's wiki hints

  eval/src/eval/          # Evaluation harness — see packages/eval/README.md for the full layout
    session_scores/       # Runtime scorers (8 modules): write_gate, pii, pii_in_tool_arguments, injection, tool_success, context_pressure, answer_verification, spoken_faithfulness
    merge_gates/          # Pre-merge regression floors — one shipped subject vs a committed baseline each
      ledger.py            #   Regenerates ledger.yaml (committed) — maps each turn_decisions probe to the main_agent prompt rule it guards; run via `uv run poe ledger`, diffed by tests/eval/test_probe_ledger.py
      turn_decisions/          #   LLM-direct YAML probes — tool selection + response text + LLM-judge rubrics (fully offline-from-codebase; needs .env.eval)
      answer_faithfulness/  #   Regression floor for the shipped ask_about_content answer shape (needs .env.eval)
    grader_validation/    # Grader-vs-human calibration before a judge is trusted to score at scale
      verifier/           #   Offline baseline harness for the ask_about_content grounding-verifier lexical check
      statement_faithfulness/ #  Statement-level fabrication/overstatement gold for ask_about_content
      merge_gate_judge/   #   calibrate.py scores Jev and Claude against human labels on the merge gate's judge questions (needs JEV_API_KEY)
    session_replays/      # Forensic re-run of recorded production sessions through prompt / policy / intent / tool-binding variants
    _shared/              # Cross-category substrate (not an eval surface) — common.py, eval_client.py,
                          #   judging.py (judge question schema + JudgeChain, JevJudge, TextJudge, JUDGE_FACTORIES, build_chain(role), the judging chain the merge gates and the merge_gate_judge calibration share),
                          #   prod_chat_ctx.py + prod_llm.py (fixture turns → the LiveKit ChatContext
                          #   production sends, streamed through the LLM built from config/models.yaml,
                          #   so evals exercise production's API surface/transport/kwargs rather than a
                          #   request assembled in the eval package)
  eval/notebooks/         # JupyterLab workbenches (launched via `poe jupyter`); naming `<mode>_<knob>__<scope>.ipynb`. Full inventory (10 notebooks) + template/jupytext/papermill conventions in packages/eval/notebooks/README.md — not enumerated here to avoid drift

  mcp/src/mcp_server/    # MCP server — see packages/mcp/README.md for the full layout
    app.py                # FastMCP entry — `python -m mcp_server.app`
    resources.py          # handlers behind the kos:// resources (pieces, views, queries, report)
    tools.py              # `search_knowledge`, `update_brief_status`, `update_note_content` tools
    _internal/            # redaction, uri — private to this package

services/
  agent/src/agent/        # LiveKit voice agent — see services/agent/README.md for the full layout
    agent.py              # NewsletterAssistant + AgentServer (LiveKit wiring, turn-entry hooks)
    model_factory.py      # Voice-loop STT + LLM/TTS FallbackAdapter chains from config/models.yaml (single-turn chains moved to core.llm). STT is deliberately NOT wrapped in a FallbackAdapter: that adapter reports itself as model/provider, and LiveKit stamps those onto the `user_turn` span, so wrapping a lone backend erases which STT ran
    _import_guard.py      # preimport_langchain_without_transformers() — imports langchain's chat-model base behind a sys.meta_path finder that hides `transformers`, so langchain's optional GPT-2-tokenizer import (unreachable here — ChatOpenAI counts with tiktoken and nothing in this repo calls get_token_ids/get_num_tokens) never loads it; saves ~0.4s and 31 MB of RSS on the per-worker process-init import that LiveKit budgets under initialize_process_timeout
    help.py               # /help response loader (reads config/help.yaml)
    input.py              # Post-STT input rewrite (voice path only) — fixes Whisper garbles before /help, /stop, and LLM see them; reads config/stt_rewrites.yaml
    speech.py             # TTS speech pipeline helpers
    tracing.py            # Langfuse / OpenTelemetry tracing setup
    memory/               # context, summarize
    subscriptions/        # from_email, from_rss, from_youtube, registry — per-source fetchers
    articulation.py       # Apply-coaching AgentTask — multi-turn articulation loop; coach gets cards + thread tail, never raw content; hands back {user_articulation, target, status}
    tools/                # @function_tool registrations (content, subscriptions, knowledge, coaching, user_context, _common)
    evaluators/run.py     # Post-session evaluator orchestrator + Langfuse posting

  frontend/src/frontend/  # NiceGUI web UI (served on port 8080)
    app.py                # Entrypoint — ui.run()
    page.py               # Single-page layout: header, drawer (articles + search), voice session, transcript, notes
    data.py               # Async data layer — facade over store modules (all DB I/O goes through here)
    ui_helpers.py          # Shared UI primitives: delete dialogs, chat messages, scroll, constants
    routes.py             # FastAPI voice-session routes — GET /token (LiveKit JWT; no room = close other session rooms + dispatch agent to a fresh one), GET /session/live (resumable/active session lookup), POST /session/end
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
  models.yaml             # STT backend + LLM primary/fallback chain + TTS voice config + the `judges:` block (which model grades each eval surface; `judges.merge_gates` is an ordered `judges` list with `mode: single | cascade`, where cascade sends `jev: true` questions to TypeSafe's Jev first and decides at or above `thresholds.pass` / at or below `thresholds.fail`, and the last judge, Claude, decides the rest; single uses the last judge only; the shipped config sets cascade — see core/judges.py); a backend declaring
                          #   `reasoning_effort` (low/medium/high) uses the OpenAI Responses API — the only
                          #   surface where a reasoning model can call tools, and where `temperature` is rejected;
                          #   backends without the key stay on Chat Completions (the Ollama fallback); coach_voice overrides the TTS voice for the apply-coaching AgentTask (audible mode-shift marker), falling back to the main tts/tts_fallback voices when a key is omitted
  subscriptions.yaml      # Subscription registry: name → Gmail query / feed_url / playlist_url; type ∈ {email_listing, email_content, rss_podcast, youtube_playlist, kp_queue}
                          #   youtube_playlist: preferred over rss_podcast when the show has a YouTube channel (captions are cheaper than Whisper)
                          #   kp_queue: knowledge-pipeline Notion Queue DB as a subscription (Status=Ready listing); drilldown reuses kp's local queue.db extraction via the `kp_queue_cache` fetcher tier
                          #   default_author: optional — overrides the author field when no author is found during fetch
  quick_replies.yaml      # UI quick-reply chip labels and messages
  speech_replacements.yaml  # TTS normalisation regex rules (markdown stripping, acronym expansion)
  stt_rewrites.yaml         # Post-STT input rewrite regex rules (Whisper garble fixes); symmetric to speech_replacements.yaml, opposite direction
  datasette-metadata.yaml   # Datasette plugin config (dashboards, etc.)
  relations.yaml            # Relation taxonomy for the facts table (loaded by core/relations.py)
  help.yaml                 # Pre-rendered /help response read aloud by the agent (zero token cost per turn)
  stop.yaml                 # Deterministic stop-bypass triggers (whitelist, ≤3-word cap); agent skips LLM and acks immediately
  themes/                   # UI theme YAML files (e.g. doom-64.yaml) loaded by the frontend
  Caddyfile                 # Caddy path router: / → frontend, /mcp → MCP, /db → datasette, /logs → dozzle, /dags → dagster (host)

data/                     # Runtime — gitignored
  corpus.db            # Medium articles SQLite store (back this up)
  the_batch.db            # The Batch newsletter SQLite store
  boring_cashcow.db       # Boring Cash Cow newsletter SQLite store
  sessions.db             # Voice session transcripts + per-turn audit
  user_model.db           # Durable user model — facts + profile_attrs (never pruned)
  notes/                  # Saved voice session notes — one markdown file per note (`<date>_<slug>-<shortid>.md`) with YAML frontmatter
  briefs/                 # MCP exit-ramp briefs — one .md file per brief (<date>_<slug>-<first 8 chars of brief_id>.md; id = frontmatter `brief_id`)
  chroma/                 # (no longer used) — vector recall now reads the shared Chroma HTTP server owned by knowledge-pipeline; no local index
  research_output/        # Legacy artifacts from the retired research panel — retained on disk, no longer written

creds/                    # GCP OAuth credentials — gitignored
  gmail/
    credentials.json      # Download from Google Cloud Console
    token.json            # Auto-generated on first run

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

.github/
  workflows/ci.yml        # Tier 1 CI — `uv run poe check` on every PR and push to main; no secrets

docs/                     # Tracked reference docs — see docs/README.md
  schema/                 # SQLite DBML source-of-truth + dbdiagram.io render links

results/                  # Eval JSON output (gitignored) — written by `uv run poe test-turn-decisions`

scripts/                  # Deployment, migration, and utility scripts — see scripts/README.md

tests/                    # Tests (stay at root)
  agent/
    test_turn_decisions.py    # Thin pytest shim — imports from eval.merge_gates.turn_decisions
    conftest.py           # Fixtures: system_prompt, all_tools

# YAML turn_decisions fixtures and their harnesses live in packages/eval/ —
# see packages/eval/src/eval/merge_gates/turn_decisions/.
```

**Dependency rule:** `core/` is the only shared package. `mcp/`, `agent/`, `knowledge/` never import from each other. `frontend/` is the exception — it imports from `knowledge/` (corpus, vector_store) for the UI sidebar.

**Voice agent stack** (configurable via `config/models.yaml`):
```
STT:  OpenAI gpt-transcribe
LLM:  OpenAI gpt-4.1-mini (primary, 5s timeout) → Ollama gemma4:31b (fallback)
TTS:  Kokoro (local, http://localhost:3000/v1) → OpenAI gpt-4o-mini-tts (fallback)
```

**Content fetcher** (`knowledge/fetcher/orchestrator.py`): Every URL kind (article/web, arxiv, youtube, medium, pdf, facebook, podcast) dispatches to kp's standalone fetcher service via `POST {FETCHER_URL}/v1/fetch` over the shared `kos-network` Docker network. NA only owns the URL classification (`url_kinds.py`), the dispatcher (`orchestrator.py`), and one local tier — `kp_queue_cache` — which reads kp's `queue.db` directly via the `SIBLING_DATA_DIR` bind mount for the cross-repo Notion-queue subscription. Per-tier API keys (Jina, RapidAPI, Tavily, LlamaParse, YouTube SOCKS proxy) live in kp's env, not NA's. `fetch_and_cache(url)` is the single entry point — every successful fetch is persisted to `corpus` automatically.

**Extraction** (via `agent/tools/_common.py:extract_content`): Article fetch tools (`fetch_subscription_item`, `fetch_user_content`) post the fetched body to knowledge-pipeline's `POST /v1/extract` (`knowledge.fetcher.extract_client`), asking for three outputs in one request so they share a prompt-cache prefix: narrative — multi-section markdown rendered by `kp_queue.render_narrative_sections` and returned to the main agent's ChatContext as the tool result; topic_card — validated against the `TopicCard` pydantic schema, persisted to `corpus.topic_attrs`; followups — validated against `Followups` (4–6 questions), published to the frontend as chip suggestions. kp owns the prompts and reports which label it ran, so NA records provenance from the response rather than local config. A partial batch arrives as a 200 with named per-task errors, so one failed task leaves its siblings usable; a missing narrative falls back to raw content and deliberately drops the siblings with it. `content_type_for_source` maps NA's source keys onto kp's taxonomy — kp's prompts branch on it, and kp does not validate the value, so an unmapped key silently takes each prompt's generic branch. Because the HTTP request bypasses `core.llm`'s telemetry chokepoint, `_record_extraction_calls` writes the `core_llm_calls` rows explicitly (`extract_narrative` / `extract_topic_card` / `extract_followups`), which `eval.session_replays` reads its canned tool results from. Raw content never enters the main agent's ChatContext. `ask_about_content` loads full content from SQLite for deep-dive follow-ups and always runs a structured call against the `ContentAnswer` schema — `core.grounding.build_citable_units` chunks the source into citable units, `core.grounding_format.format_numbered_source` joins them into the `[i] unit` numbered string (same join used by the eval runners, so prod and offline eval score against identical citation indices), and the sub-agent returns a narrative plus `statements` cited against them; only the narrative is spoken to the user, and the statements/indices are traced to Langfuse as observe-only telemetry (no in-tool hedge or refuse gate). The field is `statements`, not `claims`: `claim` names knowledge-pipeline's durable, content-scoped object (extracted at ingest, accumulated into entity wiki pages), while this one is ephemeral and question-scoped, so the two repos deliberately do not share the word. Separately — like every `call_structured` invocation — the full `ContentAnswer` output JSON is persisted to `sessions.db` `core_llm_calls` (via the `core.llm.invoke._emit_telemetry` chokepoint, `caller_name='ask_about_content'`), alongside the exact numbered source in the same row's `content` column; so the statements are **queryable per-session for offline verification** (read via `session_store.get_core_llm_calls`), not Langfuse-only. Schemas live in `core.extraction.schemas` — cross-repo contract mirrored in knowledge-pipeline.

**Apply ramp** (consumption → code): retired the in-app research panel in favour of an **external agentic-CLI session** (Claude Code / Gemini CLI / Codex). The voice agent stages the hand-off via `save_brief`; the user opens their own CLI on their laptop, reads NA + kp data through the MCP server, and does the deeper desk work there. NA no longer hosts a CLI chat in-process.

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
- **Resources** (`kos://<class>/...`; ids percent-encoded as one segment): pieces `kos://piece/{corpus,session,note,brief,wiki}/{id}` (corpus = one saved item in corpus.db, whatever its medium; note id = filename stem), view `kos://view/corpus/{id}/full`, queries `kos://query/neighbors/{id}`, `kos://query/notes-by-date/{date}`, `kos://query/notes`, `kos://query/briefs`, report `kos://report/corpus-stats`
- **Tools:** `search_knowledge` (read-only semantic search), `update_brief_status` (Apply-ramp write-back — flip brief status), `update_note_content` (Edit-tool surgical replace in one voice note from a stronger agentic-CLI session)

## Setup Prerequisites

1. GCP OAuth 2.0 credentials at `creds/gmail/credentials.json` (Google Cloud Console → Gmail API → Credentials → OAuth 2.0 Client IDs)
2. `.env` file at project root — required keys (see `packages/core/src/core/config.py`):
   - `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`
   - `GROQ_API_KEY` *(optional — Whisper STT; only for the documented `config/models.yaml` revert)*
   - `OPENAI_API_KEY` *(LLM/TTS fallback)*
   - `STORAGE_SECRET` *(signs NiceGUI browser session cookies — generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`)*
   - `OLLAMA_API_KEY` *(optional — if Ollama instance requires auth)*
   - `FETCHER_URL` *(optional — default `http://kp-fetcher:8000`; kp fetcher service base URL. Per-tier API keys (Jina, RapidAPI, Tavily, LlamaParse, YouTube SOCKS proxy) live in kp's `.env`, not NA's.)*
   - `NOTION_LOOKUP_TOKEN`, `NOTION_QUEUE_DATA_SOURCE_ID` *(optional, required together to enable the `kp_queue` subscription; the token belongs to NA's own Notion integration, which the Queue database must be shared with; partial-set is rejected at boot)*
   - `NOTION_CONTEXT_DATA_SOURCE_ID` *(optional; data source id of the Notion "Agent Context" database; needs `NOTION_LOOKUP_TOKEN`; the agent syncs its active pages into `user_model.db` at session start and answers `get_user_context` from there)*
   - `SIBLING_DATA_DIR` *(optional — host path to a sibling repo's `data/` directory, currently kp's; when set, registers the `kp_queue_cache` fetcher tier (reads `<SIBLING_DATA_DIR>/queue.db`) AND is RO-mounted into NA's datasette under the `tools` compose profile. `queue.db` must exist inside it.)*
   - `MAIN_AGENT_PROMPT_LABEL` *(optional — default `v12`; selects which versioned prompt under `packages/core/src/core/prompts/main_agent/` the agent loads; recorded per-session for A/B tracking. `v12` forks `v11` with one change: answers, re-asks and sets get one unit per turn, as delivery already did. A question gets one complete answer unit, a re-ask gets one example or one new explanation, and a request about a set gets the next member as far as asked, until the user asks for the rest together. The opening's outcome (ready to apply, or durable anchors) is now a goal for the conversation, not for each turn. On the turn-pacing probes, a multi-part question passed 1 of 3 before those edits and 5 of 5 after. Not fixed: an answer that uses one of several examples still never names the others (issue #625). `v12` inherits `v11`'s coaching-on-explicit-request-only routing and `v10`'s removal of `turn.end_on_full_stop`, which is **under observation, not settled**: with the ban (`v9`) 14% of substantive assistant turns ended on a question; without it (`v6`-`v8`) 42-53%. If the rate climbs back toward 40%, the ban was load-bearing and should return with the name-the-remainder rule declaring itself an exception. `v12` inherits `v9`'s delivery-unit contract and therefore still requires the primary backend's `reasoning_effort: high` in `config/models.yaml`. Set `v11` to A/B the previous behaviour.)*
   - `SESSION_SUMMARY_PROMPT_LABEL` *(optional — default `v1`; selects which versioned prompt under `packages/core/src/core/prompts/session_summary/` the post-session summariser loads)*
   - `ARTICULATION_COACH_PROMPT_LABEL` *(optional — default `coach_v1`; selects which versioned prompt under `packages/core/src/core/prompts/articulation/` the apply-coaching AgentTask loads)*
   - `ASK_ABOUT_CONTENT_PROMPT_LABEL` *(optional — default `v3`; selects which file under `packages/core/src/core/prompts/ask_about_content/` the `ask_about_content` tool loads as its source-only base instruction. `v3` speaks a short projection governed by the answer's cited `statements`, with no `[i]` markers, and emits one atomic fact per statement (so the grounding judge scores each fact in isolation). `v2` and `base_v1` are the historical record, not maintained A/B arms — their prose still names a `claims` field the schema dropped. Citations do not vanish (structured output binds the live schema, so the model emits `statements` whatever the prose calls them), but every rule in them reasoning about "claims" points at a name the schema no longer uses, with unmeasured effect on item count and hedging.)*
   - `DATA_DIR` *(optional — default repo-relative `data/`; override to relocate all SQLite DBs and notes. Containers should set explicitly.)*
   - `CONFIG_DIR` *(optional — default repo-relative `config/`; override to relocate all YAML config files. Containers should set explicitly.)*
   - `CREDS_DIR` *(optional — default repo-relative `creds/`; override to relocate Gmail OAuth credentials + token. Containers should set explicitly.)*
   - `JUPYTER_SERVER_TOKEN` *(optional — dev-only; auth token for `poe jupyter` JupyterLab server and jupyter MCP client)*
   - `CHROMA_HOST` *(optional — default `chroma`; host of the shared Chroma HTTP server on kos-network; override to `localhost` when running against a tunnelled/forwarded server)*
   - `CHROMA_PORT` *(optional — default `8000`; port of the shared Chroma HTTP server)*
   - `CHROMA_EMBEDDING_MODEL` *(optional — default `text-embedding-3-small`; OpenAI embedding model NA uses to embed recall queries; MUST match the producer's embedding model)*
   - `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` *(Phase 2+)*
3. `uv` installed
4. (no longer required) ~~`ffmpeg`~~ — podcast cutover delegates audio handling to kp's fetcher service
5. `OLLAMA_API_KEY` for Ollama Cloud with the `gemma4:31b` model accessible (fallback LLM)
6. Kokoro TTS server running at `http://localhost:3000/v1` *(optional — falls back to OpenAI TTS)*
