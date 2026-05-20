# Database schemas

Canonical schema documentation for the three SQLite databases used by
`newsletter-assistant`. One DBML file per DB so each renders to its own
[dbdiagram.io](https://dbdiagram.io/d) view without inter-DB clutter.

| DB | DBML | Source-of-truth | Live path |
|---|---|---|---|
| `sessions.db` | [`sessions.dbml`](sessions.dbml) | `packages/knowledge/src/knowledge/session_store.py` | `data/sessions.db` |
| `raw_store.db` | [`raw_store.dbml`](raw_store.dbml) | `packages/knowledge/src/knowledge/store.py` (+ `packages/mcp/src/mcp_server/_internal/extraction_cache.py` for `extractions`) | `data/raw_store.db` |
| `research.db` | [`research.dbml`](research.dbml) | `packages/knowledge/src/knowledge/research_store.py` | `data/research.db` |

## Rendering

Each file uses [DBML](https://dbml.dbdiagram.io/home/). To view a diagram:

1. Open [dbdiagram.io/d](https://dbdiagram.io/d).
2. Paste one of the `.dbml` files into the editor — the ER diagram renders
   on the right with table groupings, foreign keys, and column-level notes.

VS Code in-editor preview: install the **DBML Live Preview** extension.
Local PNG/SVG render:

```bash
npx -y @softwaretechnik/dbml-renderer -i docs/schema/sessions.dbml -o /tmp/sessions.svg
```

## Edit protocol

Any PR that adds, removes, or modifies a `CREATE TABLE` statement in the
files below must update the corresponding DBML **in the same PR**:

| Source file | DBML to update |
|---|---|
| `packages/knowledge/src/knowledge/session_store.py` | `sessions.dbml` |
| `packages/knowledge/src/knowledge/store.py` | `raw_store.dbml` |
| `packages/mcp/src/mcp_server/_internal/extraction_cache.py` | `raw_store.dbml` |
| `packages/knowledge/src/knowledge/research_store.py` | `research.dbml` |

For columns added via `ALTER TABLE`, update the column list in the
relevant `Table` block.

## Drift detection

```bash
uv run poe schema-check
```

Pairs each live DB to its DBML (`scripts/check_schema.sh`). Direction is
*live DB ⊆ DBML* — tables declared in DBML but absent from the live DB
are tolerated, which handles lazy-created tables like `extractions` in
`raw_store.db` (created on first MCP `extract://` resource access via
`extraction_cache.py:128`). Table-level only for v1 — column-level
changes aren't detected. Not yet wired into `uv run poe check`.

## Cross-DB joins

SQLite doesn't enforce cross-database foreign keys, so the following are
application-level joins only (documented in DBML column notes):

- `sessions.db.policy_log.topic_content_id` → `raw_store.db.contents.content_id`
- `research.db.contexts.source_id` (when `context_type='article'`) → `raw_store.db.contents.content_id`

`sessions.db.facts.subject = 'user'` and `sessions.db.profile_attrs.user_subject = 'user'`
are the user-level identity slots (currently single-user; the schema
allows multi-user).

## Name collision

`sessions.db.sessions` and `research.db.sessions` are different tables
that share a name. Per-DB DBML files keep them unambiguous — each
renders in its own diagram with no rename needed.

## Orphan tables

Three tables exist in live DBs with no corresponding `CREATE TABLE` in
`packages/` or `services/`, and zero rows as of 2026-05-20:

- `sessions.db.preferences`
- `raw_store.db.pipeline_runs`
- `raw_store.db.processing_log`

`pipeline_runs` and `processing_log` carry column shapes
(`articles_new`, `gmail_message_id`, `source_key`) that match the
ingestion code which moved to the sibling `knowledge-pipeline` repo —
almost certainly stale artefacts from that split. `preferences` is most
likely legacy from a since-removed feature.

They're documented in their respective DBML files for honesty, flagged
`ORPHANED` in their table-level `Note`, and grouped into a red
`orphaned` table group. Pending deletion in a separate PR — the
deletion itself is cheap (0 rows, no source references), but confirming
no live consumer reads from them is the prerequisite.
