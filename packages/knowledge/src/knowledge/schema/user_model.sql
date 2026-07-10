-- User-model tables (facts, facts_history, profile_attrs) — durable user
-- state, owned by knowledge.user_store. Currently created inside
-- data/sessions.db (same file as session_store's tables); planned to move
-- into their own data/user_model.db in a later migration phase.
-- Applied idempotently (CREATE IF NOT EXISTS) on first connect per DB file.
-- Keep docs/schema/sessions.dbml in sync (verified by `poe schema-check`).

CREATE TABLE IF NOT EXISTS facts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    subject       TEXT NOT NULL DEFAULT 'user',
    relation      TEXT NOT NULL,
    object        TEXT NOT NULL,
    weight        REAL NOT NULL DEFAULT 1.0,
    source        TEXT NOT NULL DEFAULT 'user',
    created_at    TEXT NOT NULL,
    last_used_at  TEXT,
    valid_from    TEXT NOT NULL,
    valid_to      TEXT
);
CREATE INDEX IF NOT EXISTS idx_facts_relation ON facts(relation);
CREATE INDEX IF NOT EXISTS idx_facts_subject ON facts(subject);
CREATE INDEX IF NOT EXISTS idx_facts_last_used ON facts(last_used_at);
CREATE INDEX IF NOT EXISTS idx_facts_valid_to ON facts(valid_to);
CREATE UNIQUE INDEX IF NOT EXISTS uq_facts_current
    ON facts(subject, relation, object) WHERE valid_to IS NULL;

CREATE TABLE IF NOT EXISTS facts_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_id       INTEGER,
    action        TEXT NOT NULL,
    old_subject   TEXT,
    old_relation  TEXT,
    old_object    TEXT,
    new_subject   TEXT,
    new_relation  TEXT,
    new_object    TEXT,
    changed_at    TEXT NOT NULL,
    changed_by    TEXT NOT NULL DEFAULT 'user'
);
CREATE INDEX IF NOT EXISTS idx_facts_history_fact ON facts_history(fact_id);

CREATE TABLE IF NOT EXISTS profile_attrs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_subject      TEXT NOT NULL DEFAULT 'user',
    attribute         TEXT NOT NULL,
    value             TEXT NOT NULL,
    generated_at      TIMESTAMP NOT NULL,
    generator_version TEXT NOT NULL,
    source_fact_ids   TEXT NOT NULL,
    valid_from        TIMESTAMP NOT NULL,
    valid_to          TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_profile_attrs_current
    ON profile_attrs(user_subject, attribute) WHERE valid_to IS NULL;
