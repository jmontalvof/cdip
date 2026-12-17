-- CR-0009 (ADR-028): multiformat documents, storage settings editable by an administrator and resumable uploads.

ALTER TABLE document_versions DROP CONSTRAINT document_versions_media_type_check;
ALTER TABLE document_versions ADD CONSTRAINT document_versions_media_type_check CHECK (media_type IN (
    'application/pdf',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.ms-excel',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'text/csv', 'text/plain', 'text/markdown', 'application/json', 'application/xml'));

-- One row: the effective storage settings. NULL max_file_bytes / user_quota_bytes = no fixed limit.
CREATE TABLE storage_settings (
    id         integer     PRIMARY KEY CHECK (id = 1),
    settings   jsonb       NOT NULL,
    revision   integer     NOT NULL DEFAULT 1,
    updated_by text        NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Resumable uploads: bytes are appended to <blob_root>/uploads/<id>.part in order (Upload-Offset).
CREATE TABLE upload_sessions (
    id             uuid        PRIMARY KEY,
    owner_key      text        NOT NULL CHECK (owner_key ~ '^[0-9a-f]{32}$'),
    created_by     text        NOT NULL,
    format         text        NOT NULL,
    filename       text        NOT NULL,
    size_bytes     bigint      NOT NULL CHECK (size_bytes >= 1),
    received_bytes bigint      NOT NULL DEFAULT 0 CHECK (received_bytes >= 0),
    expected_sha256 text       CHECK (expected_sha256 ~ '^[0-9a-f]{64}$'),
    document_id    uuid,                                   -- new version of an existing document
    metadata       jsonb       NOT NULL DEFAULT '{}'::jsonb,
    version_meta   jsonb       NOT NULL DEFAULT '{}'::jsonb,
    state          text        NOT NULL CHECK (state IN ('open', 'completed', 'cancelled', 'expired', 'failed')),
    busy_until     timestamptz,                            -- lease while a block is being written or completed
    result_document_id uuid,
    error          text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    expires_at     timestamptz NOT NULL
);
CREATE INDEX upload_sessions_owner ON upload_sessions (owner_key, state, created_at DESC);
CREATE INDEX upload_sessions_expiry ON upload_sessions (expires_at) WHERE state = 'open';
