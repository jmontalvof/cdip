-- M07 RAG engine — initial schema (schema cdip_m07). Conversations belong to exactly one user (owner = M14 subject).

CREATE TABLE conversations (
    id         uuid        PRIMARY KEY,
    owner      text        NOT NULL,
    title      text        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX conversations_owner ON conversations (owner, updated_at DESC);

CREATE TABLE messages (
    id              uuid        PRIMARY KEY,
    conversation_id uuid        NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    role            text        NOT NULL CHECK (role IN ('user', 'assistant')),
    task            text        NOT NULL DEFAULT 'answer',
    content         text        NOT NULL,
    document_ids    uuid[]      NOT NULL DEFAULT '{}',
    citations       jsonb       NOT NULL DEFAULT '[]',
    grounded        boolean,
    status          text        NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'no_evidence', 'blocked', 'error', 'cancelled')),
    model           text,
    latency_ms      integer,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX messages_conversation ON messages (conversation_id, created_at);

-- Guardrail decisions (no document text, only the kind of event and a short reason).
CREATE TABLE guardrail_events (
    id         bigserial   PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    owner      text        NOT NULL,
    stage      text        NOT NULL CHECK (stage IN ('input', 'context', 'output')),
    kind       text        NOT NULL,
    action     text        NOT NULL CHECK (action IN ('blocked', 'neutralised', 'flagged', 'redacted'))
);
CREATE INDEX guardrail_events_at ON guardrail_events (at);

-- Real metrics for the administrative portal (no question or answer text).
CREATE TABLE rag_log (
    id          bigserial   PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    task        text        NOT NULL,
    model       text        NOT NULL,
    status      text        NOT NULL,
    sources     integer     NOT NULL,
    citations   integer     NOT NULL,
    latency_ms  integer     NOT NULL,
    first_token_ms integer
);
CREATE INDEX rag_log_at ON rag_log (at);
