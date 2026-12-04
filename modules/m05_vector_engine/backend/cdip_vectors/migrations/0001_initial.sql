-- M05 Vector engine — initial schema (schema cdip_m05; the vector extension is created there by the cdip-pg init script).
-- Only derived data: chunk text is a copy of M04's output; originals live (immutable) in M03.

CREATE TABLE consumer_offsets (
    source   text   PRIMARY KEY,           -- 'M04' (docintel.event) and 'M03' (documents.lifecycle-event)
    last_seq bigint NOT NULL DEFAULT 0
);

-- One row per document known to the index. Only active_version is served by normal searches (directive §12).
CREATE TABLE documents (
    document_id    uuid        PRIMARY KEY,
    owner          text        NOT NULL,
    state          text        NOT NULL DEFAULT 'stored' CHECK (state IN ('stored', 'archived', 'hidden')),
    active_version integer,
    latest_version integer,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX documents_owner ON documents (owner);

CREATE TABLE index_jobs (
    id           uuid        PRIMARY KEY,
    document_id  uuid        NOT NULL,
    version      integer     NOT NULL CHECK (version >= 1),
    owner        text        NOT NULL,
    reason       text        NOT NULL DEFAULT 'nuevo',
    status       text        NOT NULL CHECK (status IN ('queued', 'indexing', 'done', 'error', 'cancelled')),
    stage        text        NOT NULL DEFAULT 'en cola',
    chunks_total integer     NOT NULL DEFAULT 0,
    chunks_done  integer     NOT NULL DEFAULT 0,
    reused       integer     NOT NULL DEFAULT 0,      -- embeddings reused from the cache (deduplication)
    model        text        NOT NULL DEFAULT '',
    attempts     integer     NOT NULL DEFAULT 0,
    error        text,
    not_before   timestamptz NOT NULL DEFAULT now(),
    created_at   timestamptz NOT NULL DEFAULT now(),
    started_at   timestamptz,
    finished_at  timestamptz,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, version)
);
CREATE INDEX index_jobs_pending ON index_jobs (status, not_before) WHERE status = 'queued';
CREATE INDEX index_jobs_owner ON index_jobs (owner, created_at DESC);

-- Deduplication: one embedding per (model, normalised text), reused across versions and documents.
CREATE TABLE embedding_cache (
    content_hash text        PRIMARY KEY,         -- sha256(model + '\n' + text)
    model        text        NOT NULL,
    embedding    vector(1024) NOT NULL,
    hits         bigint      NOT NULL DEFAULT 0,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE chunks (
    id           uuid        PRIMARY KEY,         -- M04 chunk id (uuid5 of document:version:page:ordinal)
    document_id  uuid        NOT NULL REFERENCES documents (document_id) ON DELETE CASCADE,
    version      integer     NOT NULL,
    owner        text        NOT NULL,
    page         integer     NOT NULL CHECK (page >= 1),
    ordinal      integer     NOT NULL CHECK (ordinal >= 0),
    section      text,
    source       text        NOT NULL CHECK (source IN ('text', 'ocr')),
    bbox         jsonb       NOT NULL,
    text         text        NOT NULL,
    content_hash text        NOT NULL,
    model        text        NOT NULL,
    embedding    vector(1024) NOT NULL,
    tsv          tsvector    NOT NULL,
    indexed_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX chunks_doc_version ON chunks (document_id, version);
CREATE INDEX chunks_owner ON chunks (owner);
CREATE INDEX chunks_tsv ON chunks USING gin (tsv);
CREATE INDEX chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);

-- Search telemetry for real metrics (no query text is stored: it may contain personal data).
CREATE TABLE search_log (
    id          bigserial   PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    mode        text        NOT NULL,
    results     integer     NOT NULL,
    latency_ms  integer     NOT NULL,
    caller_kind text        NOT NULL
);
CREATE INDEX search_log_at ON search_log (at);
