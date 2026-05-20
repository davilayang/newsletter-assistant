# Database schema — `docs/schema.dbml`

Canonical schema documentation for the three SQLite databases used by
`newsletter-assistant`:

| DB | Source-of-truth Python file | Path |
|---|---|---|
| `sessions.db` | `packages/knowledge/src/knowledge/session_store.py` | `data/sessions.db` |
| `raw_store.db` | `packages/knowledge/src/knowledge/store.py` (+ `packages/mcp/src/mcp_server/_internal/extraction_cache.py` for `extractions`) | `data/raw_store.db` |
| `research.db` | `packages/knowledge/src/knowledge/research_store.py` | `data/research.db` |

## Rendering the diagram

[`schema.dbml`](schema.dbml) uses [DBML](https://dbml.dbdiagram.io/home/)
(Database Markup Language). To see the ER diagram:

1. Open [https://dbdiagram.io/d](https://dbdiagram.io/d)
2. Paste the contents of `docs/schema.dbml` into the editor
3. The diagram renders on the right with table groupings, foreign keys,
   and column-level notes

Use the colour-coded `TableGroup` blocks to navigate — the diagram groups
tables by role (audit / user memory / content / derived / orphaned) rather
than alphabetically.

## When to update this file

Any PR that adds, removes, or modifies a `CREATE TABLE` statement in:

- `packages/knowledge/src/knowledge/session_store.py`
- `packages/knowledge/src/knowledge/store.py`
- `packages/knowledge/src/knowledge/research_store.py`
- `packages/mcp/src/mcp_server/_internal/extraction_cache.py`

…must update `docs/schema.dbml` **in the same PR**.

For new columns added via `ALTER TABLE` migrations, update the column list
in the relevant `Table` block.

## Drift detection

Run `uv run poe schema-check` to verify the DBML hasn't drifted from the
live `.schema` of `data/*.db`. The check is **table-level only** (v1) — it
catches new/dropped tables but not column-level changes. Direction is
*live DB ⊆ DBML*: tables declared in DBML but absent from the live DB are
tolerated (handles lazy-created tables like `extractions`).

The script lives at `scripts/check_schema.sh`. It is not yet wired into
`uv run poe check` — layer in once the team is comfortable with the
no-CI-gate workflow.

## Cross-DB joins

SQLite doesn't enforce cross-database foreign keys, so the following are
application-level joins only (documented in DBML column notes):

- `sessions.db.policy_log.topic_content_id` → `raw_store.db.contents.content_id`
- `research.db.contexts.source_id` (when `context_type='article'`) → `raw_store.db.contents.content_id`

## Name collision

`sessions.db.sessions` and `research.db.sessions` are **different tables**
that happen to share a name. The DBML file renames the latter to
`research_sessions` so dbdiagram.io can resolve foreign-key arrows
correctly; `scripts/check_schema.sh` reads the `ALIAS` map at the bottom
of the DBML file to know they're equivalent.

## Orphan tables

Three tables exist in live DBs with no corresponding source `CREATE TABLE`
statement (all 0 rows as of 2026-05-20):

- `sessions.db.preferences`
- `raw_store.db.pipeline_runs`
- `raw_store.db.processing_log`

They are documented in `schema.dbml` for honesty, flagged `ORPHANED` in
their table-level `Note`, and grouped into a red `*_db__orphaned` table
group. Deletion is pending a separate ticket — see the "Findings to
resolve in follow-up" section of
`ai-plannings/2026-05-20_schema-visualisation-tooling.md`.
