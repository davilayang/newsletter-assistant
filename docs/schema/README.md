# Database schemas

Canonical schema documentation for the three SQLite databases used by
`newsletter-assistant`. One DBML file per DB so each renders to its own
[dbdiagram.io](https://dbdiagram.io/d) view without inter-DB clutter.

| DB | DBML | Rendered | Source-of-truth | Live path |
|---|---|---|---|---|
| `sessions.db` | [`sessions.dbml`](sessions.dbml) | [dbdiagram.io ↗](https://dbdiagram.io/d/sessions-6a0db7abdfb20dafcdafb301) | `packages/knowledge/src/knowledge/schema/sessions.sql` | `data/sessions.db` |
| `corpus.db` | [`corpus.dbml`](corpus.dbml) | [dbdiagram.io ↗](https://dbdiagram.io/d/corpus-6a0d987fdfb20dafcdadba96) | `packages/knowledge/src/knowledge/schema/corpus.sql` (+ `packages/mcp/src/mcp_server/_internal/extraction_cache.py` for `extractions`) | `data/corpus.db` |
| `user_model.db` | [`user_model.dbml`](user_model.dbml) | — (not yet published) | `packages/knowledge/src/knowledge/schema/user_model.sql` | `data/user_model.db` |

## Rendering

Each DB has a published dbdiagram.io render — see the **Rendered** column
in the table above for the direct URL. These are also linked from each
DB's page in Datasette (`/databases/<db>` → "📄 Schema: view diagram ↗").

The rendered URLs are **manually-uploaded snapshots** of the DBML — they
do not auto-sync. After editing a `.dbml` file, paste the new contents
into the same rendered URL (dbdiagram.io → File → Replace) so the
snapshot reflects HEAD. The rendered URL itself is stable (the `/d/<id>`
suffix persists across edits, so the link in Datasette doesn't need
updating each time).

To render a `.dbml` without uploading, you can paste it into a fresh
[dbdiagram.io/d](https://dbdiagram.io/d) editor, install the **DBML
Live Preview** VS Code extension, or render locally:

```bash
npx -y @softwaretechnik/dbml-renderer -i docs/schema/sessions.dbml -o /tmp/sessions.svg
```

## Edit protocol

Any PR that adds, removes, or modifies a `CREATE TABLE` statement in the
files below must update the corresponding DBML **in the same PR**:

| Source file | DBML to update |
|---|---|
| `packages/knowledge/src/knowledge/schema/sessions.sql` | `sessions.dbml` |
| `packages/knowledge/src/knowledge/schema/corpus.sql` | `corpus.dbml` |
| `packages/knowledge/src/knowledge/schema/user_model.sql` | `user_model.dbml` |
| `packages/mcp/src/mcp_server/_internal/extraction_cache.py` | `corpus.dbml` (the lazily-created `extractions` table) |

The DDL is no longer inline in the store modules — `session_store.py`,
`store.py`, and `user_store.py` carry no `CREATE TABLE` of their own. Each
store loads its schema text from `knowledge/schema/<name>.sql` via
`_db.py:_SCHEMA_DIR`, so that directory is where a schema change lands and
what this protocol watches. The one exception is the MCP extraction cache,
which still creates its table in Python on first `extract://` access.

For columns added via `ALTER TABLE`, update the column list in the
relevant `Table` block.

After editing a `.dbml` file, also re-paste it into the matching
dbdiagram.io URL (see the **Rendered** column in the table above) so
the published snapshot stays in sync. `uv run poe schema-check` only
catches drift between source `CREATE TABLE` and the in-repo dbml — it
cannot detect dbml-vs-dbdiagram.io drift.

## Drift detection

```bash
uv run poe schema-check
```

Pairs each live DB to its DBML (`scripts/check_schema.sh`). Direction is
*live DB ⊆ DBML* — tables declared in DBML but absent from the live DB
are tolerated, which handles lazy-created tables like `extractions` in
`corpus.db` (created on first MCP `extract://` resource access via
`extraction_cache.ensure_table()`). Table-level only for v1 — column-level
changes aren't detected. Not yet wired into `uv run poe check`.

## Cross-DB joins

SQLite doesn't enforce cross-database foreign keys, so the following are
application-level joins only (documented in DBML column notes):

- `sessions.db.policy_log.topic_content_id` → `corpus.db.contents.content_id`

`user_model.db.facts.subject = 'user'` and `user_model.db.profile_attrs.user_subject = 'user'`
are the user-level identity slots (currently single-user; the schema
allows multi-user). Both tables moved out of `sessions.db` into their own
DB in the Phase 2 split (`scripts/migrate_user_model.py`), so a query
written against the old `sessions.db.facts` path finds nothing.

## Historical: orphan-table drop (2026-05-20)

Three tables previously sat in the live DBs with no corresponding
`CREATE TABLE` in `packages/` or `services/` and zero rows:
`sessions.db.preferences`, `corpus.db.pipeline_runs`, and
`corpus.db.processing_log`. The latter two were stale artefacts
left behind when the ingestion pipeline moved to the sibling
`knowledge-pipeline` repo; `preferences` was legacy from a removed
feature. Dropped via `scripts/migrate_drop_orphan_tables.py`.
