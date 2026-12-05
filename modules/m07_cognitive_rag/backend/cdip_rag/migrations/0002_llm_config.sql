-- M07 — provider-independent LLM configuration (CR-0007, LLM providers). Embeddings stay in M05 (not configured here).
-- One row per configuration version; exactly one is active. Credentials are stored ENCRYPTED (Fernet, key from a Docker
-- secret) and never returned by the API. Every change is also audited in M14.

CREATE TABLE llm_configs (
    id                    serial      PRIMARY KEY,
    created_at            timestamptz NOT NULL DEFAULT now(),
    created_by            text        NOT NULL,
    provider              text        NOT NULL CHECK (provider IN ('ollama', 'openai', 'azure_openai', 'anthropic', 'bedrock', 'gemini', 'openai_compatible')),
    endpoint              text        NOT NULL,
    fast_model            text        NOT NULL,
    precise_model         text        NOT NULL,
    temperature           real        NOT NULL CHECK (temperature >= 0 AND temperature <= 1),
    max_tokens            integer     NOT NULL CHECK (max_tokens BETWEEN 16 AND 8192),
    timeout_s             real        NOT NULL CHECK (timeout_s > 0 AND timeout_s <= 3600),
    extra                 jsonb       NOT NULL DEFAULT '{}',
    credentials_enc       text,
    external              boolean     NOT NULL DEFAULT false,
    external_confirmed_by text,
    external_confirmed_at timestamptz,
    status                text        NOT NULL CHECK (status IN ('active', 'superseded', 'failed', 'rolled_back')),
    test_result           jsonb       NOT NULL DEFAULT '{}',
    CHECK (NOT external OR external_confirmed_by IS NOT NULL OR status = 'failed')
);
CREATE UNIQUE INDEX llm_configs_one_active ON llm_configs ((status)) WHERE status = 'active';

CREATE TABLE llm_config_events (
    seq        bigserial   PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    actor      text        NOT NULL,
    action     text        NOT NULL,
    outcome    text        NOT NULL CHECK (outcome IN ('ok', 'error', 'pending_validation', 'denied')),
    config_id  integer     REFERENCES llm_configs (id),
    detail     jsonb       NOT NULL DEFAULT '{}'
);
