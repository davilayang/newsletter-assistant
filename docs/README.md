# `docs/`

Tracked, repo-facing documentation. Long-form reference for subsystems
that don't belong in `CLAUDE.md` (too detail-heavy) or in inline source
comments (too cross-cutting).

For local-only working memory — planning docs, ad-hoc field findings,
brainstorm/spec/plan artefacts from the `superpowers` skills — see the
gitignored `ai-plannings/`, `ai-findings/`, and `docs/superpowers/`
directories. Anything in this `docs/` tree is tracked and must be
self-contained (no links to gitignored paths).

## Layout

```
docs/
├── README.md           ← you are here
├── schema/             ← SQLite ER diagrams + drift-check protocol
│   ├── README.md           deep doc: edit protocol, cross-DB joins, orphan tables
│   ├── sessions.dbml       voice/text session transcripts + user memory + audit
│   ├── raw_store.dbml      fetched content + Topic Card + MCP extraction cache
│   └── research.dbml       research-panel sessions, messages, contexts, documents
└── styleguides/        ← house rules for adding new artefacts
    └── marimo.md           how to write a marimo workbench under packages/eval/notebooks/
```

## Subsystems

### [`schema/`](schema/) — SQLite database schemas

DBML source-of-truth for all three local SQLite DBs (`sessions.db`,
`raw_store.db`, `research.db`). Each DB has its own `.dbml` file and a
published [dbdiagram.io](https://dbdiagram.io) render linked from the
matching Datasette page (`/db/<db>`).

Drift between source `CREATE TABLE` and the in-repo dbml is guarded by
`uv run poe schema-check` (see `scripts/check_schema.sh`). Drift between
the in-repo dbml and the dbdiagram.io render is manual — re-paste after
every dbml edit.

See [`docs/schema/README.md`](schema/README.md) for the edit protocol,
cross-DB join hints, name-collision notes, and orphan-table catalogue.

### [`styleguides/`](styleguides/) — house rules

Conventions for adding new artefacts whose shape isn't enforced by
tooling. Currently:

- [`marimo.md`](styleguides/marimo.md) — how to write a marimo workbench
  (`packages/eval/notebooks/*.py`): cell-communication rules, mutation
  discipline, dependency convention, validation workflow.

Apply the relevant style guide before opening a PR for new content of
that shape.
