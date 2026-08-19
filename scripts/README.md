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
| `migrate_sessions_events.py` | Backfill the ordered `events` log + enriched `tool_calls` columns from legacy `turns` rows (additive; sessions with existing events are skipped) |
| `migrate_user_model.py` | Phase 2 move of `facts` / `facts_history` / `profile_attrs` out of `sessions.db` into `user_model.db` (checksum-verified copy; sources renamed `*_dormant`) |

## Data utilities

| Script | Purpose |
|---|---|
| `backfill_metadata.py` | Patch missing title/author/content_date for fully-fetched rows. Dry-run by default; `--apply` to write, `--source` / `--limit` to scope. |
| `compare_eval.py` | Compare eval results across models (N-way, coloured output) |
| `run_extraction_eval.py` | Offline extraction benchmark runner (see `packages/eval/README.md`) |
| `v4_multisession_retest.py` | Batch lock-rate measurement of `v4-no-policy` across multiple v2-labelled sessions. Loops the `ab_anchor` 4-leg config (current / anchor_on / no_policy / v4-no-policy), auto-derives `LOCK_TERMS` from each session's top recorded anchor, prints per-session + aggregate per-leg lock-rate. Edit the `SESSIONS` list before re-running. Run via `uv run --extra notebooks python scripts/v4_multisession_retest.py`. |

## Explaining a routing decision

| Script | Purpose |
|---|---|
| `reasoning_probe.py` | Replay one turn against the production prompt + tool schemas with `reasoning.summary` on, and print why the model routed it as it did. Needs `.env.eval`. |

Use it when a probe fails with "expected tool X, called none" and the reply
alone does not explain the choice. The LiveKit Responses plugin never requests
a reasoning summary and discards reasoning items from the stream, so this cannot
be a harness flag — the script calls the Responses API directly with the same
prompt and tools. Edit `build_input()` to point at the turn you are explaining.

## Scraping / dev utilities

| Script | Purpose |
|---|---|
| `headless_browser.py` | Headless browser scraping utility |
| `medium_login.py` | Medium login helper for scraping experiments |
| `test_scrape_camoufox.py` | Scraping test with Camoufox |
| `test_scrape_playwright.py` | Scraping test with Playwright |
| `smoke_test_sub_agent.py` | Manual smoke test for sub-agent LLM chain |
| `extract_shadcn_theme.py` | Extract shadcn theme tokens |
