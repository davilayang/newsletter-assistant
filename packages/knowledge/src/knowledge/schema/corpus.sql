-- data/corpus.db — unified content cache (newsletters, contents, topic_attrs).
-- Applied idempotently (CREATE IF NOT EXISTS) by knowledge.store on first
-- connect per DB file. ALTER-chain migrations stay in store.py.
-- Keep docs/schema/corpus.dbml in sync (verified by `poe schema-check`).

CREATE TABLE IF NOT EXISTS newsletters (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    gmail_message_id TEXT,
    source_key       TEXT NOT NULL,
    newsletter_date  DATE,
    subject          TEXT NOT NULL DEFAULT '',
    content_md       TEXT NOT NULL DEFAULT '',
    stored_at        TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
    UNIQUE(source_key, newsletter_date)
);

CREATE INDEX IF NOT EXISTS idx_newsletters_source_date
    ON newsletters(source_key, newsletter_date);

CREATE TABLE IF NOT EXISTS contents (
    content_id       TEXT PRIMARY KEY,
    newsletter_id    INTEGER REFERENCES newsletters(id),
    source_key       TEXT NOT NULL,
    content_origin   TEXT NOT NULL DEFAULT 'newsletter',
    content_date     DATE,
    title            TEXT NOT NULL DEFAULT '',
    author           TEXT NOT NULL DEFAULT '',
    url              TEXT,
    content_md       TEXT NOT NULL DEFAULT '',
    scrape_status    TEXT NOT NULL DEFAULT 'full',
    fetch_tier       TEXT,
    fetch_attempts   INTEGER NOT NULL DEFAULT 0,
    vector_status    TEXT NOT NULL DEFAULT 'pending',
    entity_status    TEXT NOT NULL DEFAULT 'pending',
    last_accessed_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
    -- Partial index on entity_status lives in scripts/migrate_entities_schema.py
    -- (would fail here on pre-migration DBs missing the column). Mirror that
    -- predicate (NOT IN ('indexed', 'skip')) if ever inlined.
    stored_at        TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);

CREATE INDEX IF NOT EXISTS idx_contents_newsletter_id
    ON contents(newsletter_id);
CREATE INDEX IF NOT EXISTS idx_contents_source_date
    ON contents(source_key, content_date);
CREATE INDEX IF NOT EXISTS idx_contents_vector_status
    ON contents(vector_status) WHERE vector_status NOT IN ('indexed', 'skip');
CREATE INDEX IF NOT EXISTS idx_contents_origin
    ON contents(content_origin);

CREATE TABLE IF NOT EXISTS entities (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    content_id    TEXT NOT NULL REFERENCES contents(content_id) ON DELETE CASCADE,
    mentioned_at  TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
    UNIQUE(name, content_id)
);

CREATE INDEX IF NOT EXISTS idx_entities_name    ON entities(name);
CREATE INDEX IF NOT EXISTS idx_entities_content ON entities(content_id);

CREATE TABLE IF NOT EXISTS topic_attrs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id        TEXT NOT NULL,
    attribute         TEXT NOT NULL,
    value             TEXT NOT NULL,
    generated_at      TIMESTAMP NOT NULL,
    generator_version TEXT NOT NULL,
    valid_from        TIMESTAMP NOT NULL,
    valid_to          TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_topic_attrs_current
    ON topic_attrs(content_id, attribute) WHERE valid_to IS NULL;
