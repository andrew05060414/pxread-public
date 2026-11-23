-- pxread-public schema (version 1)
--
-- Faithful subset of the upstream schema contract. The load-bearing ideas:
--
--   works ──< editions ──< revisions        concept → branch → immutable commit
--   revisions reference content by hash    content-addressed storage, one
--                                          canonical file per revision
--   everything derived is a satellite      FTS chunks, chapter segmentations
--                                          and vector files are rebuildable
--                                          caches, never the source of truth
--   sync writes an audit ledger            sync_runs + sync_run_items, like the
--                                          background-job ledger upstream

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS authors (
    id           INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS series (
    id               INTEGER PRIMARY KEY,
    title            TEXT NOT NULL,
    author_id        INTEGER REFERENCES authors(id) ON DELETE SET NULL,
    -- Self-referencing one level deep: a group under a series.
    parent_series_id INTEGER REFERENCES series(id) ON DELETE SET NULL,
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS works (
    id               INTEGER PRIMARY KEY,
    title            TEXT NOT NULL,
    original_title   TEXT,           -- title on the source platform, if different
    description      TEXT,
    author_id        INTEGER REFERENCES authors(id) ON DELETE SET NULL,
    external_source  TEXT NOT NULL DEFAULT 'unknown'
                     CHECK (external_source IN ('gutenberg', 'local', 'unknown')),
    external_id      TEXT,
    series_id        INTEGER REFERENCES series(id) ON DELETE SET NULL,
    series_order     TEXT,
    published_year   INTEGER,
    -- Plain INTEGER: the work→edition→revision chain would form a FK cycle.
    active_edition_id INTEGER,
    active_edition_locked INTEGER NOT NULL DEFAULT 0,
    -- Field-level human lock: JSON array of column names automation must not
    -- overwrite. Read only through is_field_locked()-style helpers.
    locked_fields    TEXT NOT NULL DEFAULT '[]',
    archived_at      TEXT,
    archive_reason   TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_works_title ON works(title);
CREATE INDEX IF NOT EXISTS idx_works_author ON works(author_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_works_source
    ON works(external_source, external_id) WHERE external_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS editions (
    id                     INTEGER PRIMARY KEY,
    work_id                INTEGER NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    label                  TEXT NOT NULL,      -- user-facing branch name
    kind                   TEXT NOT NULL DEFAULT 'original'
                           CHECK (kind IN ('original', 'rewrite', 'other')),
    head_revision_id       INTEGER,            -- no FK: editions↔revisions cycle
    forked_from_revision_id INTEGER,
    completeness_status    TEXT NOT NULL DEFAULT 'unknown'
                           CHECK (completeness_status IN
                               ('likely_truncated', 'probably_complete', 'unknown')),
    completeness_locked    INTEGER NOT NULL DEFAULT 0,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    UNIQUE (work_id, label)
);

CREATE TABLE IF NOT EXISTS revisions (
    id                  INTEGER PRIMARY KEY,
    edition_id          INTEGER NOT NULL REFERENCES editions(id) ON DELETE CASCADE,
    parent_revision_id  INTEGER REFERENCES revisions(id) ON DELETE SET NULL,
    file_hash           TEXT NOT NULL,         -- storage object is {file_hash}.txt
    file_size           INTEGER,
    format              TEXT,
    text_encoding       TEXT,
    original_filename   TEXT,                  -- provenance only, not searchable
    word_count          INTEGER,
    reader_text_hash    TEXT,                  -- hash of normalized reader text
    author_source       TEXT NOT NULL DEFAULT 'import'
                        CHECK (author_source IN
                            ('import', 'user', 'ai', 'deterministic', 'revert')),
    message             TEXT,
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_revisions_edition ON revisions(edition_id);
CREATE INDEX IF NOT EXISTS idx_revisions_file_hash ON revisions(file_hash);

CREATE TABLE IF NOT EXISTS tags (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    parent_tag_id INTEGER REFERENCES tags(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_tags (
    work_id INTEGER NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (work_id, tag_id)
);

-- Chapter segmentation is a satellite: a named split of one revision's text,
-- previewed then activated. Readers only see the active segmentation of the
-- edition's HEAD revision; old segmentations are kept, not deleted.
CREATE TABLE IF NOT EXISTS chapter_segmentations (
    id          INTEGER PRIMARY KEY,
    edition_id  INTEGER NOT NULL REFERENCES editions(id) ON DELETE CASCADE,
    revision_id INTEGER NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
    method      TEXT NOT NULL,
    is_active   INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chapters (
    id              INTEGER PRIMARY KEY,
    segmentation_id INTEGER NOT NULL
                    REFERENCES chapter_segmentations(id) ON DELETE CASCADE,
    ord             INTEGER NOT NULL,
    title           TEXT,
    char_start      INTEGER NOT NULL,
    word_count      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chapters_seg ON chapters(segmentation_id);

-- Full-text chunks: derived from revision text, rebuilt on every HEAD move.
CREATE TABLE IF NOT EXISTS chunks (
    id          INTEGER PRIMARY KEY,
    revision_id INTEGER NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
    ord         INTEGER NOT NULL,
    char_start  INTEGER NOT NULL,
    body        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_revision ON chunks(revision_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    body,
    content='chunks',
    content_rowid='id',
    tokenize='porter unicode61'
);

-- Incremental-sync ledger: every sync run and per-work outcome is auditable.
CREATE TABLE IF NOT EXISTS sync_runs (
    id          INTEGER PRIMARY KEY,
    corpus_dir  TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    works_seen  INTEGER NOT NULL DEFAULT 0,
    added       INTEGER NOT NULL DEFAULT 0,
    changed     INTEGER NOT NULL DEFAULT 0,
    unchanged   INTEGER NOT NULL DEFAULT 0,
    removed     INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'success', 'failed'))
);

CREATE TABLE IF NOT EXISTS sync_run_items (
    id        INTEGER PRIMARY KEY,
    run_id    INTEGER NOT NULL REFERENCES sync_runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    outcome   TEXT NOT NULL
              CHECK (outcome IN ('added', 'changed', 'unchanged', 'removed', 'failed')),
    detail    TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_items_run ON sync_run_items(run_id);
