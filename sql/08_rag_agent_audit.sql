-- Agentic RAG: tool/SQL trace on assistant messages (JSON array of steps)
ALTER TABLE rag_messages
    ADD COLUMN IF NOT EXISTS agent_tool_trace JSONB;

COMMENT ON COLUMN rag_messages.agent_tool_trace IS 'Optional: [{tool, sql, row_count, error, vector_hits}, ...] from LangGraph agent';
