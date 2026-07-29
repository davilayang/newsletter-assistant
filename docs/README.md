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
├── verification/   ← grounding the agent's spoken output (design + open questions)
│   ├── README.md       what verification is, the ask_about_content substrate,
│   │                   failure-mode taxonomy, live + offline scoring design
│   └── open-questions.md  the verifier decisions still in flight
├── personalisation/  ← encouraged-learning experience (placeholder; worked elsewhere)
│   └── README.md       scope + where the current substrate lives
└── schema/         ← SQLite ER diagrams + drift-check protocol
    ├── README.md       deep doc: edit protocol, cross-DB joins, orphan tables
    ├── sessions.dbml   voice/text session transcripts + user memory + audit
    ├── corpus.dbml  fetched content + Topic Card + MCP extraction cache
    └── research.dbml   research-panel sessions, messages, contexts, documents
```

## Subsystems

### [`verification/`](verification/) — grounding the agent's spoken output

Design doc for the guarantee that what the voice agent *says* is grounded in the
fetched source, not invented. Covers the `ask_about_content` drill-down tool's
claims + citation substrate (the checkable structure), the full failure-mode
taxonomy (code-detectable vs judge-needed), and the scoring design — a live
deterministic groundedness watch + marker-leak gate, plus offline
LLM-judge precision/recall gold where the semantic signal lives. Open verifier
decisions are tracked in [`verification/open-questions.md`](verification/open-questions.md).

### [`personalisation/`](personalisation/) — encouraged-learning experience

Placeholder for the second critical subsystem — making the agent draw the user
into producing their own articulation of what they read, rather than delivering a
summary they passively receive. Active design happens in a separate work stream;
this folder reserves the home and states the scope.

### [`schema/`](schema/) — SQLite database schemas

DBML source-of-truth for all three local SQLite DBs (`sessions.db`,
`corpus.db`, `research.db`). Each DB has its own `.dbml` file and a
published [dbdiagram.io](https://dbdiagram.io) render linked from the
matching Datasette page (`/databases/<db>`).

Drift between source `CREATE TABLE` and the in-repo dbml is guarded by
`uv run poe schema-check` (see `scripts/check_schema.sh`). Drift between
the in-repo dbml and the dbdiagram.io render is manual — re-paste after
every dbml edit.

See [`docs/schema/README.md`](schema/README.md) for the edit protocol,
cross-DB join hints, name-collision notes, and orphan-table catalogue.
