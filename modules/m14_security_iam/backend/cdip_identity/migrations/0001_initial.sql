-- M14 Security & identity — initial schema (schema cdip_m14). Applied migrations are immutable (sha256 checked).

CREATE TABLE users (
    id              uuid PRIMARY KEY,
    username        text        NOT NULL UNIQUE CHECK (username ~ '^[a-z][a-z0-9._-]{2,31}$'),
    display_name    text        NOT NULL,
    role            text        NOT NULL CHECK (role IN ('ADMINISTRADOR', 'USUARIO')),
    password_hash   text        NOT NULL,
    active          boolean     NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    last_login_at   timestamptz,
    failed_attempts integer     NOT NULL DEFAULT 0,
    locked_until    timestamptz
);

-- Sessions: only the sha256 of the opaque token is stored.
CREATE TABLE sessions (
    token_hash      text        PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    user_id         uuid        NOT NULL REFERENCES users (id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_seen_at    timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL,
    revoked_at      timestamptz,
    client          text        NOT NULL DEFAULT ''
);
CREATE INDEX sessions_user ON sessions (user_id);

CREATE TABLE audit_log (
    seq            bigserial PRIMARY KEY,
    ts             timestamptz NOT NULL DEFAULT now(),
    actor          text        NOT NULL,
    action         text        NOT NULL,
    target         text        NOT NULL DEFAULT '',
    outcome        text        NOT NULL CHECK (outcome IN ('ok', 'denied', 'error')),
    source_module  text        NOT NULL DEFAULT 'M14',
    correlation_id text        NOT NULL DEFAULT '',
    detail         jsonb       NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX audit_log_ts ON audit_log (ts DESC);
CREATE FUNCTION audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END $$;
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_append_only();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_append_only();
