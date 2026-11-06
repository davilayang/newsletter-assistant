# scripts/

Deployment, migration, and utility scripts. Run from the project root via `uv run python scripts/<name>.py` (Python) or `bash scripts/<name>.sh` (shell).

## Deployment

| Script | Purpose |
|---|---|
| `bootstrap-hcloud.sh` | Hetzner Cloud server provisioning |
| `bootstrap-k3s.sh` | K3s cluster setup |
| `deploy-hcloud.sh` | Deploy to Hetzner |
| `deploy-pi.sh` | Deploy to Raspberry Pi |
| `setup-tailscale.sh` | Configure Tailscale on deploy target |
| `setup-youtube-proxy.sh` | Install microsocks SOCKS5 proxy on Pi for YouTube transcript fetching |
| `generate-local-ca-cert.sh` | Generate local CA cert for HTTPS dev (Caddy) |
| `check_kokoros.py` | Check a Kokoros TTS server against the contract the agent relies on (configured voices return real speech, `stream:true` answers `audio/pcm` clause by clause, 24 kHz speech rate). Run before bumping the pinned image digest: `uv run python scripts/check_kokoros.py --image <ref>` (starts and removes the container) or `--url http://127.0.0.1:8880/v1`. Exits 1 on a failed check, 2 if unreachable. Timings are only meaningful on the prod host. |

## Setup / configuration

| Script | Purpose |
|---|---|
| `setup_langfuse_scores.py` | Create Langfuse score configs from the code registry (`eval.session_scores.registry`) |

## One-time DB migrations

Run each once on an existing DB; all are idempotent.

| Script | Purpose |
|---|---|
| `migrate_content_origin.py` | Backfill `content_origin` column in `corpus.db` |
| `migrate_drop_turns.py` | Phase 3 turns→events cutover: backfill `events` (via `migrate_sessions_events.py`), rename `turns` → `turns_dormant`, stamp `user_version = 3` on `sessions.db`. Drop `turns_dormant` manually after soak. |
| `migrate_entities_schema.py` | Add entities table + `contents.entity_status` column |
| `migrate_last_accessed_at.py` | Add/backfill required `contents.last_accessed_at` column |
| `migrate_notes_per_file.py` | Split legacy per-day note markdown into one file per note |
| `migrate_note_id_header.py` | Add a `note_id: <filename stem>` frontmatter line to notes that lack one, inserted as text so the rest of each file stays byte-identical. Dry run by default; `--apply` to write |
| `migrate_sessions_events.py` | Backfill the ordered `events` log + enriched `tool_calls` columns from legacy `turns` rows (additive; sessions with existing events are skipped) |
| `migrate_user_model.py` | Phase 2 move of `facts` / `facts_history` / `profile_attrs` out of `sessions.db` into `user_model.db` (checksum-verified copy; sources renamed `*_dormant`) |

## Data utilities

| Script | Purpose |
|---|---|
| `backfill_metadata.py` | Patch missing title/author/content_date for fully-fetched rows. Dry-run by default; `--apply` to write, `--source` / `--limit` to scope. |
| `compare_eval.py` | Compare eval results across models (N-way, coloured output) |
| `harvest_search_baseline.py` | Record what NA's search shows today, per probe, depth (5 and 10) and lane (corpus, sessions, notes, briefs, wiki), as harvest format v2: the raw chunk ranking with full chunk text, and the items each lane's reference caller keeps. MCP `search_knowledge` is the reference for corpus, sessions and notes; voice `recall`'s behaviour, read through `core.briefs` and `knowledge.wiki_pages`, for briefs and wiki. knowledge-pipeline's searcher port is checked against it. It reads the live Chroma, corpus.db, sessions.db, the notes and briefs directories and kp's wiki files, so it runs in the production MCP container, with the asks passed as a line built by `--prelude`. In the same session, copy corpus.db off the VM with SQLite's backup API over a read-only connection. The module docstring has both exact commands. Both outputs hold private titles and chunks: they go to knowledge-pipeline's gitignored `data/eval_snapshots/`, never to a tracked path. |
| `check_probe_provenance.py` | Check each `turn_decisions` probe's declared `provenance:` fidelity level (L0 synthetic … L4 verbatim) against recorded prod sessions, read-only via Datasette over Tailscale (not CI-runnable). Exits 1 on a false level; 2 if prod is unreachable. `uv run python scripts/check_probe_provenance.py <fixture.yaml> [--declare-base L2 --probe NAME]`. |
| `v4_multisession_retest.py` | Batch lock-rate measurement of `v4-no-policy` across multiple v2-labelled sessions. Loops the `ab_anchor` 4-leg config (current / anchor_on / no_policy / v4-no-policy), auto-derives `LOCK_TERMS` from each session's top recorded anchor, prints per-session + aggregate per-leg lock-rate. Edit the `SESSIONS` list before re-running. Run via `uv run --extra notebooks python scripts/v4_multisession_retest.py`. |

## Explaining a routing decision

| Script | Purpose |
|---|---|
| `reasoning_replay.py` | Replay a **`turn_decisions` probe** by name and print why the model decided as it did. Builds the request from the probe's own scripted turns. |
| `reasoning_probe.py` | Replay an **ad-hoc scenario** that has no probe — a production-session turn, a shape you suspect, a deleted fixture. Edit `SCENARIO` in the file. |

```bash
set -a; source .env.eval; set +a
uv run python scripts/reasoning_replay.py 5 save_cue__opens_the_note_door
uv run python scripts/reasoning_probe.py 6
```

Reach for these when a probe fails and the reply alone doesn't explain the
choice — "expected tool X, called none", or the right tool with a wrong
argument.

**Why a script and not a harness flag.** The reasoning summary only appears when
the request carries `reasoning.summary`, and LiveKit's Responses plugin never
asks for it and would discard it anyway: reasoning items arrive inside
`response.completed`, are type-checked in `_handle_response_completed`, and are
dropped — nothing reads `item.summary`. A `config/models.yaml` flag would buy
billed summary tokens nothing can read. Both scripts call the Responses API
directly with the same prompt and tools production uses, reading the live
`MAIN_AGENT_PROMPT_LABEL` rather than pinning one.

**Read a result as a sample, not a recording.** Reasoning from a past run is
gone; these issue new generations. Measured 2026-09-12 across 45 replays, four
of five known agent defects fire intermittently — between 1-in-5 and 2-in-4 — so
a handful of clean samples means the branch is rare, not absent. Size the sample
count accordingly.

**One bias to know about.** A scripted assistant turn is not what the agent would
have said. A generic scripted summary made one scenario call its tool every time
where a summary that had enumerated the topic did not, so reconstructions that
freeze the assistant turn look healthier than production.

## Dev utilities

| Script | Purpose |
|---|---|
| `extract_shadcn_theme.py` | Extract shadcn theme tokens |
