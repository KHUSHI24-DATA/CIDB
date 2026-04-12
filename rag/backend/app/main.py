from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv()

from app.chat_service import run_rag_chat
from app.config import get_settings
from app.db import get_conn


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=16000)
    session_id: str | None = None


class CitationModel(BaseModel):
    index: int
    boq_line_id: int
    project_name: str | None = None
    source_file: str | None = None
    sheet_name: str | None = None
    excel_row: int | None = None
    ref_code: str | None = None
    inferred_section_code: str | None = None
    hierarchy_level: str | None = Field(
        default=None,
        description="Effective Prodesign enum (section|preambles|…); inferred from ref depth when unset.",
    )
    ref_depth: int | None = None
    ref_level_label: str | None = None
    similarity: float
    excerpt: str


class UsageModel(BaseModel):
    model: str
    embedding_model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    embedding_prompt_tokens: int
    embedding_total_tokens: int
    combined_total_tokens: int


class RoutingModel(BaseModel):
    """How the agent combined SQL vs vector (from tool trace)."""

    mode: str
    label: str
    sql_calls: int = 0
    vector_calls: int = 0
    schema_calls: int = 0
    sql_rows_returned: int = 0
    vector_chunks_retrieved: int = 0
    had_sql_error: bool = False


class ChatResponse(BaseModel):
    session_id: str
    message_id: int
    reply: str
    citations: list[CitationModel]
    usage: UsageModel
    retrieval_count: int
    routing: RoutingModel


def create_app() -> FastAPI:
    app = FastAPI(title="CIDB RAG API", version="1.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health():
        s = get_settings()
        openai_ok = bool(s.openai_api_key)
        embedding_rows: int | None = None
        db_error: str | None = None
        try:
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT count(*)::bigint AS c FROM boq_line_embeddings")
                    row = cur.fetchone()
                    embedding_rows = int(row["c"]) if row else 0
        except Exception as e:
            db_error = str(e)
        return {
            "status": "ok",
            "service": "cidb-rag",
            "openai_api_key_configured": openai_ok,
            "rag_sql_first": s.rag_sql_first,
            "rag_auto_sql_first": s.rag_auto_sql_first,
            "rag_hybrid": s.rag_hybrid,
            "embedding_row_count": embedding_rows,
            "database_error": db_error,
        }

    @app.post("/api/chat", response_model=ChatResponse)
    def chat(body: ChatRequest):
        try:
            result = run_rag_chat(body.message.strip(), body.session_id)
        except ValueError as e:
            raise HTTPException(status_code=503, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        return ChatResponse(**result)

    static_root = get_settings().static_dir or os.environ.get("STATIC_DIR")
    if static_root and Path(static_root).is_dir():
        static_path = Path(static_root)
        assets = static_path / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/{full_path:path}")
        async def spa(full_path: str):
            if full_path.startswith("api"):
                raise HTTPException(404)
            try:
                base = static_path.resolve()
                candidate = (static_path / full_path).resolve()
                candidate.relative_to(base)
            except ValueError:
                raise HTTPException(404) from None
            if candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(static_path / "index.html")

    return app


app = create_app()
