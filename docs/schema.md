# Database schemas — `docs/schema/`

Canonical schema documentation for the three SQLite databases used by
`newsletter-assistant`, split one DBML file per DB so each renders to its
own dbdiagram.io view without inter-DB clutter.

| DB | DBML | Source-of-truth Python file | Live path |
|---|---|---|---|
| `sessions.db` | [`docs/schema/sessions.dbml`](schema/sessions.dbml) | `packages/knowledge/src/knowledge/session_store.py` | `data/sessions.db` |
| `raw_store.db` | [`docs/schema/raw_store.dbml`](schema/raw_store.dbml) | `packages/knowledge/src/knowledge/store.py` (+ `packages/mcp/src/mcp_server/_internal/extraction_cache.py` for `extractions`) | `data/raw_store.db` |
| `research.db` | [`docs/schema/research.dbml`](schema/research.dbml) | `packages/knowledge/src/knowledge/research_store.py` | `data/research.db` |

## Rendering the diagrams

Each `.dbml` file uses [DBML](https://dbml.dbdiagram.io/home/) (Database
Markup Language). To see an ER diagram:

1. Open [https://dbdiagram.io/d](https://dbdiagram.io/d)
2. Paste the contents of one `docs/schema/*.dbml` file into the editor
3. The diagram renders on the right with table groupings, foreign keys,
   and column-level notes

For VS Code in-editor preview, install the **DBML Live Preview**
extension. For a local PNG/SVG render:

```bash
npx -y @softwaretechnik/dbml-renderer -i docs/schema/sessions.dbml -o /tmp/sessions.svg
```

## When to update these files

Any PR that adds, removes, or modifies a `CREATE TABLE` statement in:

| Touched file | DBML to update |
|---|---|
| `packages/knowledge/src/knowledge/session_store.py` | `docs/schema/sessions.dbml` |
| `packages/knowledge/src/knowledge/store.py` | `docs/schema/raw_store.dbml` |
| `packages/mcp/src/mcp_server/_internal/extraction_cache.py` | `docs/schema/raw_store.dbml` |
| `packages/knowledge/src/knowledge/research_store.py` | `docs/schema/research.dbml` |

…must update the corresponding DBML **in the same PR**.

For new columns added via `ALTER TABLE` migrations, update the column
list in the relevant `Table` block.

## Drift detection

Run `uv run poe schema-check` to verify each DBML matches the live
`.schema` of its DB. The check is **table-level only** (v1) — it catches
new/dropped tables but not column-level changes. Direction is *live DB ⊆
DBML*: tables declared in DBML but absent from the live DB are tolerated
(handles lazy-created tables like `raw_store.db.extractions`).

The script lives at `scripts/check_schema.sh`. It is not yet wired into
`uv run poe check` — layer in once the team is comfortable with the
no-CI-gate workflow.

## Cross-DB joins

SQLite doesn't enforce cross-database foreign keys, so the following are
application-level joins only (documented in DBML column notes):

- `sessions.db.policy_log.topic_content_id` → `raw_store.db.contents.content_id`
- `research.db.contexts.source_id` (when `context_type='article'`) → `raw_store.db.contents.content_id`

A field shared by `sessions.db.facts` and `sessions.db.profile_attrs` —
`facts.subject = 'user'` and `profile_attrs.user_subject = 'user'` — is
the user-level identity slot. Currently single-user; the schema allows
multi-user.

## Name collision

`sessions.db.sessions` and `research.db.sessions` are **different tables**
that share a name. They live in separate DBML files, so each renders
unambiguously in dbdiagram.io. Inside `research.dbml` the table is just
called `sessions`; treat the DB name as the disambiguator.

## Orphan tables

Three tables exist in live DBs with no corresponding source `CREATE TABLE`
statement (all 0 rows as of 2026-05-20):

- `sessions.db.preferences`
- `raw_store.db.pipeline_runs`
- `raw_store.db.processing_log`

They are documented in their respective DBML files for honesty, flagged
`ORPHANED` in their table-level `Note`, and grouped into a red `orphaned`
table group. Deletion is pending a separate ticket — see the "Findings to
resolve in follow-up" section of
`ai-plannings/2026-05-20_schema-visualisation-tooling.md`.
