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
| `setup-langfuse.sh` | Create Langfuse score configs from `config/langfuse_scores.yaml` |

## One-time DB migrations

Run each once on an existing DB; all are idempotent.

| Script | Purpose |
|---|---|
| `migrate_content_origin.py` | Backfill `content_origin` column in `raw_store.db` |
| `migrate_entities_schema.py` | Add entities table + `contents.entity_status` column |
| `migrate_last_accessed_at.py` | Add/backfill required `contents.last_accessed_at` column |
| `migrate_research_db.py` | Schema updates to `research.db` |

## Data utilities

| Script | Purpose |
|---|---|
| `backfill_metadata.py` | Patch missing title/author/content_date for fully-fetched rows. Dry-run by default; `--apply` to write, `--source` / `--limit` to scope. |
| `reembed.py` | Re-embed all content in ChromaDB |
| `compare_eval.py` | Compare eval results across models (N-way, coloured output) |
| `run_extraction_eval.py` | Offline extraction benchmark runner (see `packages/eval/README.md`) |

## Scraping / dev utilities

| Script | Purpose |
|---|---|
| `headless_browser.py` | Headless browser scraping utility |
| `medium_login.py` | Medium login helper for scraping experiments |
| `test_scrape_camoufox.py` | Scraping test with Camoufox |
| `test_scrape_playwright.py` | Scraping test with Playwright |
| `smoke_test_sub_agent.py` | Manual smoke test for sub-agent LLM chain |
| `extract_shadcn_theme.py` | Extract shadcn theme tokens |
| `probe_intent_classifier_outputs.py` | Characterise the `intent_classifier_*` chain's structured-output adherence (`ok` / `bare-valid` / `near-miss` / `embedded` / `garbage`). Re-run after any fallback-model swap before assuming the wrap+parse recovery in `agent/memory/intent_classifier.py` still covers the dominant failure mode. |
