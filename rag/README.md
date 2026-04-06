# CIDB RAG (retrieval + chat + citations)

## What it does

- **Retrieval:** embeds the user question (`text-embedding-3-small`, 1536-d) and runs **pgvector** similarity search on `boq_line_embeddings` × priced `boq_lines`.
- **Grounding:** injects a **read-only DATABASE SUMMARY** (project counts, top projects by sum, `project_system_costs` rollups) so Phase-1 style questions have numeric context when present.
- **Generation:** `gpt-4o-mini` (configurable) answers with **inline [n] citations** mapped to BOQ rows.
- **Audit:** each turn is stored in `rag_sessions`, `rag_messages` (with **prompt / completion / total** tokens plus **embedding** token fields), and `rag_citations`.

## Docker

From repo root:

```bash
docker compose up -d --build rag
```

Open **http://localhost:8000** (override with `RAG_PORT` in `.env`).

Requires: Postgres with migrations through **`06_rag_audit.sql`**, populated BOQ data, and **`OPENAI_API_KEY`**. Embeddings must exist in `boq_line_embeddings` (run the main `cidb` loader + embed step).

## Local development

**Backend** (`f:\CIDB\rag\backend`):

```powershell
pip install -r requirements.txt
# .env at repo root or here: DATABASE_URL, OPENAI_API_KEY
uvicorn app.main:app --reload --port 8000
```

**Frontend** (`f:\CIDB\rag\web`):

```powershell
npm install
npm run dev
```

Vite dev server proxies `/api` → `http://127.0.0.1:8000`. Without a built `dist`, run the API without `STATIC_DIR` so only `/api/*` and `/docs` are served.

## API

- `POST /api/chat` — body `{ "message": "...", "session_id": "<uuid optional>" }`
- `GET /api/health`

Interactive docs: `/docs`.
