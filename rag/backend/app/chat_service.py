from __future__ import annotations

import re
import uuid as uuid_mod
from typing import Any

import psycopg.errors
from openai import OpenAI
from psycopg.types.json import Json

from app.agent.graph import run_agent_chat
from app.chat_routing import should_prefer_sql_first
from app.prodesign_ref import citation_hierarchy_fields
from app.config import get_settings
from app.db import get_conn
from app.hybrid_rag_chat import run_hybrid_rag_chat
from app.retrieval import RetrievedChunk
from app.sql_first_chat import run_sql_first_chat


def _coerce_ref_depth(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _parse_citation_indices(text: str, max_n: int) -> set[int]:
    found: set[int] = set()
    for m in re.finditer(r"\[(\d+)\]", text):
        try:
            i = int(m.group(1))
            if 1 <= i <= max_n:
                found.add(i)
        except ValueError:
            continue
    return found


def _hybrid_citations(
    chunks: list[RetrievedChunk],
    sql_source_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Vector hits first [1..k], then SQL-backed rows [k+1..] for the citations panel."""
    out: list[dict[str, Any]] = []
    for c in chunks:
        desc = (c.description or "")[:280] + ("…" if c.description and len(c.description) > 280 else "")
        h = citation_hierarchy_fields(c.hierarchy_level, c.ref_code, ref_depth=c.ref_depth)
        out.append(
            {
                "index": len(out) + 1,
                "boq_line_id": c.boq_line_id,
                "project_name": c.project_name,
                "source_file": c.source_file,
                "sheet_name": None,
                "excel_row": None,
                "ref_code": c.ref_code,
                "inferred_section_code": c.inferred_section_code,
                "similarity": round(c.similarity, 4),
                "excerpt": desc,
                **h,
            }
        )
    for sr in sql_source_rows:
        if not isinstance(sr, dict) or sr.get("boq_line_id") is None:
            continue
        desc = sr.get("description") or ""
        excerpt = desc[:280] + ("…" if len(desc) > 280 else "")
        loc = []
        if sr.get("sheet_name"):
            loc.append(f"sheet {sr.get('sheet_name')}")
        if sr.get("excel_row") is not None:
            loc.append(f"row {sr.get('excel_row')}")
        if loc:
            excerpt = f"[{', '.join(loc)}] {excerpt}".strip()
        h = citation_hierarchy_fields(
            sr.get("hierarchy_level"),
            sr.get("ref_code"),
            ref_depth=_coerce_ref_depth(sr.get("ref_depth")),
        )
        out.append(
            {
                "index": len(out) + 1,
                "boq_line_id": int(sr["boq_line_id"]),
                "project_name": sr.get("project_name"),
                "source_file": sr.get("source_file"),
                "sheet_name": sr.get("sheet_name"),
                "excel_row": sr.get("excel_row"),
                "ref_code": sr.get("ref_code"),
                "inferred_section_code": sr.get("inferred_section_code"),
                "similarity": 1.0,
                "excerpt": excerpt,
                **h,
            }
        )
    return out


def _parse_session_id(raw: str | None) -> str | None:
    if not raw or not str(raw).strip():
        return None
    try:
        uuid_mod.UUID(str(raw).strip())
        return str(raw).strip()
    except ValueError:
        return None


def run_rag_chat(
    user_message: str,
    session_id: str | None,
) -> dict[str, Any]:
    settings = get_settings()
    if not settings.openai_api_key:
        raise ValueError("OPENAI_API_KEY is not set")

    sid_in = _parse_session_id(session_id)
    client = OpenAI(api_key=settings.openai_api_key)

    use_sql_first_only = settings.rag_sql_first or (
        settings.rag_auto_sql_first and should_prefer_sql_first(user_message)
    )
    if settings.rag_sql_first:
        ar = run_sql_first_chat(user_message, settings=settings, client=client)
    elif settings.rag_hybrid:
        ar = run_hybrid_rag_chat(user_message, settings=settings, client=client)
    elif use_sql_first_only:
        ar = run_sql_first_chat(user_message, settings=settings, client=client)
    else:
        ar = run_agent_chat(user_message, settings=settings, client=client)
    assistant_text = ar.get("reply") or ""
    chunks = ar.get("vector_chunks") or []
    sql_source_rows = ar.get("sql_source_rows") or []
    tool_trace = ar.get("tool_trace") or []
    routing = ar.get("routing") or {}

    prompt_tokens = int(ar.get("prompt_tokens") or 0)
    completion_tokens = int(ar.get("completion_tokens") or 0)
    total_tokens = int(ar.get("total_tokens") or prompt_tokens + completion_tokens)
    emb_pt = int(ar.get("embedding_prompt_tokens") or 0)
    emb_tot = int(ar.get("embedding_total_tokens") or 0)

    citations_out: list[dict[str, Any]] = []
    if ar.get("hybrid"):
        citations_out = _hybrid_citations(chunks, sql_source_rows)
    elif sql_source_rows:
        for sr in sql_source_rows:
            if not isinstance(sr, dict) or sr.get("boq_line_id") is None:
                continue
            desc = sr.get("description") or ""
            excerpt = desc[:280] + ("…" if len(desc) > 280 else "")
            loc = []
            if sr.get("sheet_name"):
                loc.append(f"sheet {sr.get('sheet_name')}")
            if sr.get("excel_row") is not None:
                loc.append(f"row {sr.get('excel_row')}")
            if loc:
                excerpt = f"[{', '.join(loc)}] {excerpt}".strip()
            h = citation_hierarchy_fields(
                sr.get("hierarchy_level"),
                sr.get("ref_code"),
                ref_depth=_coerce_ref_depth(sr.get("ref_depth")),
            )
            citations_out.append(
                {
                    "index": len(citations_out) + 1,
                    "boq_line_id": int(sr["boq_line_id"]),
                    "project_name": sr.get("project_name"),
                    "source_file": sr.get("source_file"),
                    "sheet_name": sr.get("sheet_name"),
                    "excel_row": sr.get("excel_row"),
                    "ref_code": sr.get("ref_code"),
                    "inferred_section_code": sr.get("inferred_section_code"),
                    "similarity": 1.0,
                    "excerpt": excerpt,
                    **h,
                }
            )
    else:
        max_idx = max((c.citation_index for c in chunks), default=0)
        cited = _parse_citation_indices(assistant_text, max_idx)
        index_to_chunk = {c.citation_index: c for c in chunks}
        for idx in sorted(cited):
            c = index_to_chunk.get(idx)
            if not c:
                continue
            excerpt = (c.description or "")[:280] + (
                "…" if c.description and len(c.description) > 280 else ""
            )
            h = citation_hierarchy_fields(c.hierarchy_level, c.ref_code, ref_depth=c.ref_depth)
            citations_out.append(
                {
                    "index": idx,
                    "boq_line_id": c.boq_line_id,
                    "project_name": c.project_name,
                    "source_file": c.source_file,
                    "sheet_name": None,
                    "excel_row": None,
                    "ref_code": c.ref_code,
                    "inferred_section_code": c.inferred_section_code,
                    "similarity": round(c.similarity, 4),
                    "excerpt": excerpt,
                    **h,
                }
            )

    sid = sid_in
    title = user_message[:200] if user_message else "Chat"
    trace_json = Json(tool_trace) if tool_trace else None

    with get_conn() as conn:
        with conn.cursor() as cur:
            if not sid:
                cur.execute(
                    "INSERT INTO rag_sessions (title) VALUES (%s) RETURNING session_id",
                    (title,),
                )
                sid = str(cur.fetchone()["session_id"])
            else:
                cur.execute(
                    "SELECT 1 FROM rag_sessions WHERE session_id = %s::uuid",
                    (sid,),
                )
                if not cur.fetchone():
                    cur.execute(
                        "INSERT INTO rag_sessions (session_id, title) VALUES (%s::uuid, %s)",
                        (sid, title),
                    )
                cur.execute(
                    "UPDATE rag_sessions SET updated_at = now() WHERE session_id = %s::uuid",
                    (sid,),
                )

            cur.execute(
                """
                INSERT INTO rag_messages (session_id, role, content, model)
                VALUES (%s::uuid, 'user', %s, NULL)
                """,
                (sid, user_message),
            )

            assistant_params = (
                sid,
                assistant_text,
                settings.openai_chat_model,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                emb_pt,
                emb_tot,
                trace_json,
            )
            try:
                cur.execute(
                    """
                    INSERT INTO rag_messages (
                      session_id, role, content, model,
                      prompt_tokens, completion_tokens, total_tokens,
                      embedding_prompt_tokens, embedding_total_tokens,
                      agent_tool_trace
                    )
                    VALUES (
                      %s::uuid, 'assistant', %s, %s,
                      %s, %s, %s, %s, %s, %s
                    )
                    RETURNING message_id
                    """,
                    assistant_params,
                )
            except psycopg.errors.UndefinedColumn:
                cur.execute(
                    """
                    INSERT INTO rag_messages (
                      session_id, role, content, model,
                      prompt_tokens, completion_tokens, total_tokens,
                      embedding_prompt_tokens, embedding_total_tokens
                    )
                    VALUES (
                      %s::uuid, 'assistant', %s, %s,
                      %s, %s, %s, %s, %s
                    )
                    RETURNING message_id
                    """,
                    assistant_params[:-1],
                )
            message_id = int(cur.fetchone()["message_id"])

            for cit in citations_out:
                cur.execute(
                    """
                    INSERT INTO rag_citations (
                      message_id, citation_index, boq_line_id,
                      project_name, source_file, ref_code, description_excerpt, similarity
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        message_id,
                        cit["index"],
                        cit["boq_line_id"],
                        cit["project_name"],
                        cit["source_file"],
                        cit["ref_code"],
                        cit["excerpt"],
                        cit["similarity"],
                    ),
                )
        conn.commit()

    return {
        "session_id": sid,
        "message_id": message_id,
        "reply": assistant_text,
        "citations": citations_out,
        "usage": {
            "model": settings.openai_chat_model,
            "embedding_model": settings.openai_embedding_model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "embedding_prompt_tokens": emb_pt,
            "embedding_total_tokens": emb_tot,
            "combined_total_tokens": total_tokens + emb_tot,
        },
        "retrieval_count": (
            len(citations_out)
            if ar.get("hybrid")
            else (len(chunks) if chunks else len(citations_out))
        ),
        "routing": routing,
    }
