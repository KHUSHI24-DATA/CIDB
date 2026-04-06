-- RAG chat audit: sessions, messages (with token usage), citations to BOQ lines
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS rag_sessions (
    session_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag_messages (
    message_id              BIGSERIAL PRIMARY KEY,
    session_id              UUID NOT NULL REFERENCES rag_sessions (session_id) ON DELETE CASCADE,
    role                    TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content                 TEXT NOT NULL,
    model                   TEXT,
    prompt_tokens           INTEGER,
    completion_tokens       INTEGER,
    total_tokens            INTEGER,
    embedding_prompt_tokens INTEGER,
    embedding_total_tokens  INTEGER,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_rag_messages_session ON rag_messages (session_id, created_at);

CREATE TABLE IF NOT EXISTS rag_citations (
    citation_id        BIGSERIAL PRIMARY KEY,
    message_id         BIGINT NOT NULL REFERENCES rag_messages (message_id) ON DELETE CASCADE,
    citation_index     INTEGER NOT NULL,
    boq_line_id        BIGINT REFERENCES boq_lines (boq_line_id) ON DELETE SET NULL,
    project_name       TEXT,
    source_file        TEXT,
    ref_code           TEXT,
    description_excerpt TEXT,
    similarity         NUMERIC(12, 6)
);

CREATE INDEX IF NOT EXISTS idx_rag_citations_message ON rag_citations (message_id);
