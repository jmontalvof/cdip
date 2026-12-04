-- M03 Document Repository — initial schema (schema cdip_m03, owned by the application role created at init).
-- Migrations are immutable once applied: the runner stores and verifies their sha256.

CREATE TABLE documents (
    id              uuid PRIMARY KEY,
    owner_key       text        NOT NULL CHECK (owner_key ~ '^[0-9a-f]{32}$'),
    title           text        NOT NULL,
    state           text        NOT NULL CHECK (state IN ('stored', 'archived', 'deleted', 'purged', 'quarantined')),
    current_version integer     NOT NULL CHECK (current_version >= 0),
    classification  text        NOT NULL CHECK (classification IN ('public', 'internal', 'confidential')),
    tags            jsonb       NOT NULL DEFAULT '[]'::jsonb,
    legal_hold      boolean     NOT NULL DEFAULT false,
    created_at      timestamptz NOT NULL,
    created_by      text        NOT NULL,
    updated_at      timestamptz NOT NULL,
    deleted_at      timestamptz,
    purge_after     timestamptz,
    purged_at       timestamptz
);
CREATE INDEX documents_owner_page ON documents (owner_key, created_at DESC, id DESC);
CREATE INDEX documents_purge_due ON documents (purge_after) WHERE state = 'deleted';

-- Physical content, content-addressed and scoped to the owner: duplicates are detected only inside one owner's
-- space, so no user can learn anything about another user's documents.
CREATE TABLE blobs (
    owner_key        text        NOT NULL CHECK (owner_key ~ '^[0-9a-f]{32}$'),
    sha256           text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes       bigint      NOT NULL CHECK (size_bytes >= 0),
    ref_count        integer     NOT NULL CHECK (ref_count >= 0),
    stored_at        timestamptz NOT NULL,
    last_verified_at timestamptz,
    verify_status    text        NOT NULL CHECK (verify_status IN ('ok', 'corrupted', 'missing')),
    PRIMARY KEY (owner_key, sha256)
);
CREATE INDEX blobs_verify_due ON blobs (last_verified_at NULLS FIRST);

CREATE TABLE document_versions (
    document_id       uuid        NOT NULL REFERENCES documents (id),
    version           integer     NOT NULL CHECK (version >= 1),
    owner_key         text        NOT NULL,
    sha256            text        NOT NULL,
    size_bytes        bigint      NOT NULL,
    media_type        text        NOT NULL CHECK (media_type = 'application/pdf'),
    original_filename text        NOT NULL,
    page_count        integer,
    pdf_version       text,
    encrypted         boolean     NOT NULL,
    active_content    jsonb       NOT NULL,
    integrity         text        NOT NULL CHECK (integrity IN ('ok', 'quarantined')),
    created_at        timestamptz NOT NULL,
    created_by        text        NOT NULL,
    PRIMARY KEY (document_id, version),
    FOREIGN KEY (owner_key, sha256) REFERENCES blobs (owner_key, sha256)
);
CREATE INDEX document_versions_blob ON document_versions (owner_key, sha256);

-- A version is immutable: only its integrity flag may change (quarantine / release).
CREATE FUNCTION versions_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.document_id, NEW.version, NEW.owner_key, NEW.sha256, NEW.size_bytes, NEW.media_type,
        NEW.original_filename, NEW.page_count, NEW.pdf_version, NEW.encrypted, NEW.active_content,
        NEW.created_at, NEW.created_by)
       IS DISTINCT FROM
       (OLD.document_id, OLD.version, OLD.owner_key, OLD.sha256, OLD.size_bytes, OLD.media_type,
        OLD.original_filename, OLD.page_count, OLD.pdf_version, OLD.encrypted, OLD.active_content,
        OLD.created_at, OLD.created_by) THEN
        RAISE EXCEPTION 'document versions are immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER document_versions_immutable BEFORE UPDATE ON document_versions
    FOR EACH ROW EXECUTE FUNCTION versions_immutable();

-- Append-only audit trail.
CREATE TABLE audit_log (
    seq            bigserial PRIMARY KEY,
    ts             timestamptz NOT NULL DEFAULT now(),
    actor          text        NOT NULL,
    action         text        NOT NULL,
    document_id    uuid,
    version        integer,
    correlation_id text        NOT NULL,
    detail         jsonb       NOT NULL DEFAULT '{}'::jsonb
);
CREATE FUNCTION audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END $$;
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_append_only();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_append_only();

-- Transactional outbox: an event exists if and only if its change was committed.
CREATE TABLE outbox (
    seq            bigserial PRIMARY KEY,
    occurred_at    timestamptz NOT NULL DEFAULT now(),
    event_type     text        NOT NULL,
    owner_key      text        NOT NULL,
    document_id    uuid        NOT NULL,
    version        integer,
    correlation_id text        NOT NULL,
    data           jsonb       NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX outbox_owner_seq ON outbox (owner_key, seq);
