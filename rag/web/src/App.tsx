import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import "./App.css";

type Citation = {
  index: number;
  boq_line_id: number;
  project_name: string | null;
  source_file: string | null;
  /** Excel sheet tab name (SQL / BOQ sources). */
  sheet_name?: string | null;
  /** 1-based Excel row as stored at ingest. */
  excel_row?: number | null;
  ref_code: string | null;
  inferred_section_code: string | null;
  /** Prodesign enum (section, measured_item, …); may be inferred from ref depth. */
  hierarchy_level?: string | null;
  ref_depth?: number | null;
  ref_level_label?: string | null;
  similarity: number;
  excerpt: string;
};

type Usage = {
  model: string;
  embedding_model: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  embedding_prompt_tokens: number;
  embedding_total_tokens: number;
  combined_total_tokens: number;
};

type Routing = {
  mode: string;
  label: string;
  sql_calls: number;
  vector_calls: number;
  schema_calls: number;
  sql_rows_returned: number;
  vector_chunks_retrieved: number;
  had_sql_error: boolean;
};

type Msg =
  | { role: "user"; content: string }
  | {
      role: "assistant";
      content: string;
      citations: Citation[];
      usage: Usage;
      retrieval_count: number;
      routing: Routing;
    };

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const send = useCallback(async () => {
    const text = input.trim();
    if (!text || loading) return;
    setInput("");
    setError(null);
    setMessages((m) => [...m, { role: "user", content: text }]);
    setLoading(true);
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, session_id: sessionId }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const d = (data as { detail?: unknown }).detail;
        let msg: string;
        if (typeof d === "string") msg = d;
        else if (Array.isArray(d))
          msg = d.map((x: { msg?: string }) => x.msg || JSON.stringify(x)).join("; ");
        else if (d && typeof d === "object")
          msg = JSON.stringify(d);
        else msg = res.statusText;
        throw new Error(`${res.status} ${msg}`.trim() || "Request failed");
      }
      setSessionId(data.session_id);
      const routing = (data as { routing?: Routing }).routing;
      setMessages((m) => [
        ...m,
        {
          role: "assistant",
          content: data.reply,
          citations: data.citations || [],
          usage: data.usage,
          retrieval_count: data.retrieval_count ?? 0,
          routing: routing ?? {
            mode: "direct",
            label: "—",
            sql_calls: 0,
            vector_calls: 0,
            schema_calls: 0,
            sql_rows_returned: 0,
            vector_chunks_retrieved: 0,
            had_sql_error: false,
          },
        },
      ]);
    } catch (e) {
      const errText = e instanceof Error ? e.message : String(e);
      setError(errText);
      setMessages((m) => [
        ...m,
        {
          role: "assistant",
          content:
            `**Could not complete request.** ${errText}\n\nIf this mentions the API or network, ensure the RAG container is up (\`docker compose up rag\`) or Vite can reach port 8000. If it says \`OPENAI_API_KEY\`, add the key to \`.env\` next to \`docker-compose.yml\` and recreate the \`rag\` service. Open \`/api/health\` to see \`openai_api_key_configured\` and \`embedding_row_count\`.`,
          citations: [],
          usage: {
            model: "—",
            embedding_model: "—",
            prompt_tokens: 0,
            completion_tokens: 0,
            total_tokens: 0,
            embedding_prompt_tokens: 0,
            embedding_total_tokens: 0,
            combined_total_tokens: 0,
          },
          retrieval_count: 0,
          routing: {
            mode: "direct",
            label: "—",
            sql_calls: 0,
            vector_calls: 0,
            schema_calls: 0,
            sql_rows_returned: 0,
            vector_chunks_retrieved: 0,
            had_sql_error: false,
          },
        },
      ]);
    } finally {
      setLoading(false);
    }
  }, [input, loading, sessionId]);

  const newChat = () => {
    setSessionId(null);
    setMessages([]);
    setError(null);
  };

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">CIDB</span>
          <span className="brand-sub">RAG · BOQ intelligence</span>
        </div>
        <button type="button" className="new-chat" onClick={newChat}>
          + New conversation
        </button>
        <p className="hint">
          The model picks <strong>SQL</strong> (aggregates, filters), <strong>Vector</strong> (similar lines), or{" "}
          <strong>hybrid</strong> (SQL then vector on a narrowed set). Each reply shows which path ran. Citations{" "}
          <span className="cite-tag">[n]</span> map to vector sources.
        </p>
        {sessionId && (
          <p className="session mono">
            Session
            <br />
            {sessionId.slice(0, 8)}…
          </p>
        )}
      </aside>

      <main className="main">
        <header className="topbar">
          <h1>Ask about costs, systems, and BOQ data</h1>
          {error && <span className="err">{error}</span>}
        </header>

        <div className="thread">
          {messages.length === 0 && (
            <div className="empty">
              <h2>Example questions</h2>
              <ul>
                <li>
                  <strong>SQL:</strong> Total raw_cost by system_code across all projects.
                </li>
                <li>
                  <strong>Vector:</strong> Find priced lines similar to “630 kVA transformer”.
                </li>
                <li>
                  <strong>Hybrid:</strong> Office projects only — lines most similar to DN50 uPVC pipe.
                </li>
                <li>
                  <strong>SQL:</strong> Average project_system_costs raw_cost per m² where GFA is known.
                </li>
              </ul>
            </div>
          )}

          {messages.map((msg, i) =>
            msg.role === "user" ? (
              <div key={i} className="bubble user">
                {msg.content}
              </div>
            ) : (
              <div key={i} className="bubble assistant">
                <div className="markdown">
                  <ReactMarkdown>{msg.content}</ReactMarkdown>
                </div>
                <div className="routing-bar" aria-label="Retrieval routing">
                  <span className={`routing-pill mode-${msg.routing.mode}`}>{msg.routing.label}</span>
                  <span className="routing-detail mono">
                    SQL calls {msg.routing.sql_calls}
                    {msg.routing.sql_rows_returned > 0
                      ? ` · ${msg.routing.sql_rows_returned} rows`
                      : ""}
                    {" · "}
                    Vector calls {msg.routing.vector_calls}
                    {msg.routing.vector_chunks_retrieved > 0
                      ? ` · ${msg.routing.vector_chunks_retrieved} hits`
                      : ""}
                    {msg.routing.had_sql_error ? " · SQL error (see reply)" : ""}
                  </span>
                </div>
                <div className="meta-row">
                  <span className="mono">
                    Chunks: {msg.retrieval_count} · Model: {msg.usage.model} · Emb:{" "}
                    {msg.usage.embedding_model}
                  </span>
                </div>
                <div className="tokens mono">
                  <strong>Tokens (this turn)</strong>
                  <span>
                    prompt {msg.usage.prompt_tokens} · completion {msg.usage.completion_tokens} · chat
                    total {msg.usage.total_tokens}
                  </span>
                  <span>
                    embedding in {msg.usage.embedding_prompt_tokens} · emb. total{" "}
                    {msg.usage.embedding_total_tokens}
                  </span>
                  <span className="combined">
                    combined total (chat + embedding) {msg.usage.combined_total_tokens}
                  </span>
                </div>
                {msg.citations.length > 0 && (
                  <div className="citations">
                    <div className="citations-title">
                      {msg.routing.mode === "hybrid"
                        ? "Hybrid sources (vector + SQL)"
                        : msg.routing.sql_calls > 0 && msg.routing.vector_calls === 0
                          ? "SQL sources (workbook location)"
                          : "Sources cited"}
                    </div>
                    <ol>
                      {msg.citations.map((c) => (
                        <li key={c.index}>
                          <span className="cite-idx">[{c.index}]</span>{" "}
                          <strong>{c.project_name || "—"}</strong> ·{" "}
                          <span className="mono">{c.source_file || "—"}</span>
                          {(c.sheet_name || c.excel_row != null) && (
                            <>
                              {" "}
                              · sheet <span className="mono">{c.sheet_name || "—"}</span>
                              {c.excel_row != null && (
                                <>
                                  {" "}
                                  · Excel row <span className="mono">{c.excel_row}</span>
                                </>
                              )}
                            </>
                          )}
                          {" "}
                          · ref <span className="mono">{c.ref_code || "—"}</span>
                          {c.ref_level_label && (
                            <>
                              {" "}
                              · <span className="prodesign-level">{c.ref_level_label}</span>
                            </>
                          )}
                          {" "}
                          · boq_line_id <span className="mono">{c.boq_line_id}</span>
                          {c.inferred_section_code && (
                            <> · section {c.inferred_section_code}</>
                          )}
                          <span className="sim"> sim {c.similarity}</span>
                          <div className="excerpt">{c.excerpt}</div>
                        </li>
                      ))}
                    </ol>
                  </div>
                )}
              </div>
            )
          )}

          {loading && (
            <div className="bubble assistant thinking">
              Retrieving context and generating answer…
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <div className="composer">
          <textarea
            rows={2}
            placeholder="Ask about BOQ lines, materials, systems, projects…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void send();
              }
            }}
            disabled={loading}
          />
          <button type="button" className="send" onClick={() => void send()} disabled={loading}>
            Send
          </button>
        </div>
      </main>
    </div>
  );
}
