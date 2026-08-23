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
├── README.md       ← you are here
├── verification/   ← grounding the agent's spoken output
│   ├── README.md       problem statement + doc map + code map
│   ├── approaches.md   failure-mode taxonomy; verify approaches (current/considered/why-not)
│   ├── decisions.md    consolidated decisions (aggregated from the Notion Decisions DB)
│   └── evaluations.md  the evals that validated the implemented approaches
├── personalisation/  ← encouraged-learning experience (placeholder; worked elsewhere)
│   └── README.md       scope + where the current substrate lives
└── schema/         ← SQLite ER diagrams + drift-check protocol
    ├── README.md       deep doc: edit protocol, cross-DB joins, orphan tables
    ├── sessions.dbml   voice/text session transcripts + audit
    ├── corpus.dbml     fetched content + Topic Card + MCP extraction cache
    └── user_model.dbml durable user memory — facts, facts_history, Profile Card
```

## Subsystems

### [`verification/`](verification/) — grounding the agent's spoken output

Design doc set for the guarantee that what the voice agent *says* is grounded in
the fetched source, not invented. Split into: the problem + scope + code map
(`README.md`); the failure-mode taxonomy and the verify approaches — current,
considered, and why-not (`approaches.md`); the consolidated locked/pending
decisions, aggregated from the Notion Decisions DB (`decisions.md`); and the evals
that validated each implemented approach (`evaluations.md`).

### [`personalisation/`](personalisation/) — encouraged-learning experience

Placeholder for the second critical subsystem — making the agent draw the user
into producing their own articulation of what they read, rather than delivering a
summary they passively receive. Active design happens in a separate work stream;
this folder reserves the home and states the scope.

### [`schema/`](schema/) — SQLite database schemas

DBML source-of-truth for all three local SQLite DBs (`sessions.db`,
`corpus.db`, `user_model.db`). Each DB has its own `.dbml` file. Two of
the three (`sessions`, `corpus`) also have a published
[dbdiagram.io](https://dbdiagram.io) render linked from the matching
Datasette page (`/databases/<db>`); `user_model` has neither a published
render nor a Datasette metadata block yet, so its `.dbml` is the only
view of it.

Drift between source `CREATE TABLE` and the in-repo dbml is guarded by
`uv run poe schema-check` (see `scripts/check_schema.sh`). Drift between
the in-repo dbml and the dbdiagram.io render is manual — re-paste after
every dbml edit.

See [`docs/schema/README.md`](schema/README.md) for the edit protocol,
cross-DB join hints, name-collision notes, and orphan-table catalogue.
