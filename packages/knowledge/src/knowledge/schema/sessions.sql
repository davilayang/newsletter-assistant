-- data/sessions.db — episodic session audit (sessions, turns, events,
-- tool_calls, llm_events, lens_log, policy_log, core_llm_calls).
-- Applied idempotently (CREATE IF NOT EXISTS) by knowledge.session_store on
-- first connect per DB file. ALTER-chain migrations stay in session_store.py.
-- Keep docs/schema/sessions.dbml in sync (verified by `poe schema-check`).

CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    started_at    TIMESTAMP NOT NULL,
    ended_at      TIMESTAMP,
    summary       TEXT
);

CREATE TABLE IF NOT EXISTS turns (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id),
    role          TEXT NOT NULL,
    content       TEXT NOT NULL,
    timestamp     TIMESTAMP NOT NULL,
    tool_call_id  TEXT
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id);

CREATE TABLE IF NOT EXISTS tool_calls (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    tool_name     TEXT NOT NULL,
    arguments     TEXT,
    result        TEXT,
    is_error      INTEGER NOT NULL DEFAULT 0,
    timestamp     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id);

CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    seq           INTEGER NOT NULL,
    timestamp     TEXT NOT NULL,
    type          TEXT NOT NULL,
    content       TEXT,
    tool_call_ref INTEGER REFERENCES tool_calls(id),
    group_id      TEXT,
    agent         TEXT,
    UNIQUE(session_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id);

CREATE TABLE IF NOT EXISTS llm_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    model_label   TEXT NOT NULL,
    is_fallback   INTEGER NOT NULL DEFAULT 0,
    ttft_ms       REAL,
    total_ms      REAL,
    input_tokens  INTEGER,
    output_tokens INTEGER,
    timestamp     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_llm_events_session ON llm_events(session_id);

-- lens_log: FROZEN AS OF v0.31.0 — production lens injection was deleted; no
-- new rows are written. CREATE kept so historical rows in existing DBs remain
-- queryable and fresh DBs still get the table.
CREATE TABLE IF NOT EXISTS lens_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    turn_index    INTEGER NOT NULL,
    lens          TEXT NOT NULL,
    chosen_by     TEXT NOT NULL,
    topic         TEXT,
    timestamp     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lens_log_session ON lens_log(session_id);
CREATE INDEX IF NOT EXISTS idx_lens_log_lens ON lens_log(lens);

CREATE TABLE IF NOT EXISTS policy_log (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    turn_index         INTEGER NOT NULL,
    intent             TEXT NOT NULL,
    opening_angle      TEXT NOT NULL,
    hook_anchor        TEXT,
    next_move_type     TEXT NOT NULL,
    topic_content_id   TEXT,
    profile_attr_count INTEGER NOT NULL,
    topic_prompt_label TEXT,
    timestamp          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_policy_log_session ON policy_log(session_id);
CREATE INDEX IF NOT EXISTS idx_policy_log_intent ON policy_log(intent);

CREATE TABLE IF NOT EXISTS core_llm_calls (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    caller_name     TEXT NOT NULL,
    instruction     TEXT,
    content         TEXT NOT NULL,
    output          TEXT NOT NULL,
    schema_name     TEXT,
    prompt_label    TEXT,
    model_label     TEXT NOT NULL,
    is_fallback     INTEGER NOT NULL DEFAULT 0,
    duration_ms     REAL,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    cached_tokens   INTEGER,
    generation_hash TEXT,
    timestamp       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_core_llm_calls_session ON core_llm_calls(session_id);
CREATE INDEX IF NOT EXISTS idx_core_llm_calls_session_caller
    ON core_llm_calls(session_id, caller_name);
