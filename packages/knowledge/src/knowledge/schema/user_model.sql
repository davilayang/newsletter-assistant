-- data/user_model.db — durable user model (facts, facts_history,
-- profile_attrs, context_pages), owned by knowledge.user_store. Never pruned. Existing rows
-- were moved out of sessions.db by scripts/migrate_user_model.py (Phase 2).
-- Applied idempotently (CREATE IF NOT EXISTS) on first connect per DB file.
-- Keep docs/schema/user_model.dbml in sync (verified by `poe schema-check`).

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

CREATE TABLE IF NOT EXISTS context_pages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    notion_page_id   TEXT NOT NULL,
    name             TEXT NOT NULL,
    aliases          TEXT NOT NULL DEFAULT '',
    body_md          TEXT NOT NULL,
    truncated        INTEGER NOT NULL DEFAULT 0,
    notion_edited_at TEXT NOT NULL,
    synced_at        TEXT NOT NULL,
    valid_from       TEXT NOT NULL,
    valid_to         TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_context_pages_current
    ON context_pages(notion_page_id) WHERE valid_to IS NULL;
