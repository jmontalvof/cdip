-- M04 Document intelligence — initial schema (schema cdip_m04). Only DERIVED data: originals live (immutable) in M03.

-- Position in the event streams M04 consumes (restart-safe, exactly-once job creation via UNIQUE below).
CREATE TABLE consumer_offsets (
    source   text   PRIMARY KEY,
    last_seq bigint NOT NULL DEFAULT 0
);

CREATE TABLE jobs (
    id          uuid        PRIMARY KEY,
    document_id uuid        NOT NULL,
    version     integer     NOT NULL CHECK (version >= 1),
    owner       text        NOT NULL,
    sha256      text        NOT NULL DEFAULT '',
    status      text        NOT NULL CHECK (status IN ('queued', 'processing', 'done', 'error', 'cancelled')),
    stage       text        NOT NULL DEFAULT 'en cola',
    pages_total integer     NOT NULL DEFAULT 0,
    pages_done  integer     NOT NULL DEFAULT 0,
    attempts    integer     NOT NULL DEFAULT 0,
    error       text,
    not_before  timestamptz NOT NULL DEFAULT now(),
    created_at  timestamptz NOT NULL DEFAULT now(),
    started_at  timestamptz,
    finished_at timestamptz,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, version)
);
CREATE INDEX jobs_pending ON jobs (status, not_before) WHERE status = 'queued';
CREATE INDEX jobs_owner ON jobs (owner, created_at DESC);

CREATE TABLE documents (
    document_id  uuid        NOT NULL,
    version      integer     NOT NULL,
    owner        text        NOT NULL,
    sha256       text        NOT NULL,
    page_count   integer     NOT NULL,
    metadata     jsonb       NOT NULL,
    outline      jsonb       NOT NULL,
    ocr_pages    integer     NOT NULL,
    table_count  integer     NOT NULL,
    image_count  integer     NOT NULL,
    chars        integer     NOT NULL,
    chunk_count  integer     NOT NULL,
    duration_s   real        NOT NULL,
    processed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (document_id, version)
);

CREATE TABLE pages (
    document_id    uuid    NOT NULL,
    version        integer NOT NULL,
    page           integer NOT NULL CHECK (page >= 1),
    width          real    NOT NULL,
    height         real    NOT NULL,
    rotation       integer NOT NULL DEFAULT 0,
    source         text    NOT NULL CHECK (source IN ('text', 'ocr', 'empty')),
    ocr_confidence real,
    text           text    NOT NULL,
    lines          jsonb   NOT NULL,
    PRIMARY KEY (document_id, version, page),
    FOREIGN KEY (document_id, version) REFERENCES documents (document_id, version) ON DELETE CASCADE
);

CREATE TABLE tables (
    document_id uuid    NOT NULL,
    version     integer NOT NULL,
    page        integer NOT NULL,
    idx         integer NOT NULL,
    bbox        jsonb   NOT NULL,
    rows        jsonb   NOT NULL,
    PRIMARY KEY (document_id, version, page, idx),
    FOREIGN KEY (document_id, version) REFERENCES documents (document_id, version) ON DELETE CASCADE
);

CREATE TABLE images (
    document_id uuid    NOT NULL,
    version     integer NOT NULL,
    page        integer NOT NULL,
    idx         integer NOT NULL,
    bbox        jsonb   NOT NULL,
    width       integer,
    height      integer,
    PRIMARY KEY (document_id, version, page, idx),
    FOREIGN KEY (document_id, version) REFERENCES documents (document_id, version) ON DELETE CASCADE
);

CREATE TABLE chunks (
    id          uuid    PRIMARY KEY,
    document_id uuid    NOT NULL,
    version     integer NOT NULL,
    owner       text    NOT NULL,
    page        integer NOT NULL,
    ordinal     integer NOT NULL,
    text        text    NOT NULL,
    bbox        jsonb   NOT NULL,
    section     text    NOT NULL DEFAULT '',
    source      text    NOT NULL CHECK (source IN ('text', 'ocr')),
    UNIQUE (document_id, version, page, ordinal),
    FOREIGN KEY (document_id, version) REFERENCES documents (document_id, version) ON DELETE CASCADE
);
CREATE INDEX chunks_doc ON chunks (document_id, version, page, ordinal);

-- Transactional outbox for M05 (docintel.event): published iff the change was committed.
CREATE TABLE outbox (
    seq         bigserial   PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    event_type  text        NOT NULL,
    document_id uuid        NOT NULL,
    version     integer,
    owner       text        NOT NULL,
    data        jsonb       NOT NULL DEFAULT '{}'::jsonb
);
