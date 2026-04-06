from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from openai import OpenAI

from app.config import Settings, get_settings
from app.db import get_conn


@dataclass
class RetrievedChunk:
    citation_index: int
    boq_line_id: int
    project_name: str | None
    source_file: str | None
    ref_code: str | None
    inferred_section_code: str | None
    description: str | None
    unit: str | None
    quantity: Any
    unit_rate: Any
    amount: Any
    similarity: float
    hierarchy_level: str | None = None
    ref_depth: int | None = None
    parent_ref: str | None = None


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(str(float(x)) for x in vec) + "]"


def embed_query(text: str, client: OpenAI, settings: Settings) -> tuple[list[float], dict[str, int]]:
    resp = client.embeddings.create(model=settings.openai_embedding_model, input=text)
    emb = list(resp.data[0].embedding)
    usage = getattr(resp, "usage", None)
    meta = {"prompt": 0, "total": 0}
    if usage is not None:
        meta["prompt"] = int(getattr(usage, "prompt_tokens", 0) or 0)
        meta["total"] = int(getattr(usage, "total_tokens", 0) or meta["prompt"])
    return emb, meta


def search_similar(
    embedding: list[float],
    top_k: int,
    candidate_boq_line_ids: list[int] | None = None,
) -> list[RetrievedChunk]:
    lit = _vector_literal(embedding)
    out: list[RetrievedChunk] = []
    id_filter = ""
    params: dict = {"emb": lit, "k": top_k}
    if candidate_boq_line_ids:
        id_filter = " AND bl.boq_line_id = ANY(%(ids)s::bigint[])"
        params["ids"] = candidate_boq_line_ids
    sql = f"""
        SELECT
            bl.boq_line_id,
            p.project_name,
            sd.file_name,
            bl.ref_code,
            bl.inferred_section_code,
            bl.description,
            bl.unit,
            bl.quantity,
            bl.unit_rate,
            bl.amount,
            bl.hierarchy_level,
            CASE
                WHEN bl.ref_code IS NULL OR trim(bl.ref_code) = '' THEN NULL::integer
                ELSE array_length(string_to_array(trim(bl.ref_code), '.'), 1)
            END AS ref_depth,
            bl.parent_ref,
            1 - (e.embedding <=> %(emb)s::vector) AS similarity
        FROM boq_line_embeddings e
        JOIN boq_lines bl ON bl.boq_line_id = e.boq_line_id
        JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
        JOIN projects p ON p.project_id = bl.project_id
        WHERE bl.is_priced_line
        {id_filter}
        ORDER BY e.embedding <=> %(emb)s::vector
        LIMIT %(k)s
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    for i, row in enumerate(rows, start=1):
        rd = row.get("ref_depth")
        out.append(
            RetrievedChunk(
                citation_index=i,
                boq_line_id=int(row["boq_line_id"]),
                project_name=row.get("project_name"),
                source_file=row.get("file_name"),
                ref_code=row.get("ref_code"),
                inferred_section_code=row.get("inferred_section_code"),
                description=(row.get("description") or "")[:1200],
                unit=row.get("unit"),
                quantity=row.get("quantity"),
                unit_rate=row.get("unit_rate"),
                amount=row.get("amount"),
                similarity=float(row["similarity"] or 0),
                hierarchy_level=row.get("hierarchy_level"),
                ref_depth=int(rd) if rd is not None else None,
                parent_ref=row.get("parent_ref"),
            )
        )
    return out


def build_context_blocks(chunks: list[RetrievedChunk], *, start_index: int = 1) -> str:
    parts = []
    for j, c in enumerate(chunks):
        idx = start_index + j
        hier = " | ".join(
            x
            for x in (
                f"level={c.hierarchy_level}" if c.hierarchy_level else "",
                f"ref_depth={c.ref_depth}" if c.ref_depth is not None else "",
                f"parent={c.parent_ref}" if c.parent_ref else "",
            )
            if x
        )
        head = (
            f"[{idx}] Project: {c.project_name or '—'} | "
            f"File: {c.source_file or '—'} | Ref: {c.ref_code or '—'} | "
            f"Section: {c.inferred_section_code or '—'}"
        )
        if hier:
            head += f"\nHierarchy: {hier}"
        parts.append(
            f"{head}\n"
            f"Qty: {c.quantity} | Unit: {c.unit or '—'} | Rate: {c.unit_rate} | Amount: {c.amount}\n"
            f"Description: {c.description or '—'}"
        )
    return "\n\n".join(parts)


def renumber_chunks(chunks: list[RetrievedChunk], start_index: int) -> list[RetrievedChunk]:
    out = []
    for j, c in enumerate(chunks):
        out.append(
            RetrievedChunk(
                citation_index=start_index + j,
                boq_line_id=c.boq_line_id,
                project_name=c.project_name,
                source_file=c.source_file,
                ref_code=c.ref_code,
                inferred_section_code=c.inferred_section_code,
                description=c.description,
                unit=c.unit,
                quantity=c.quantity,
                unit_rate=c.unit_rate,
                amount=c.amount,
                similarity=c.similarity,
                hierarchy_level=c.hierarchy_level,
                ref_depth=c.ref_depth,
                parent_ref=c.parent_ref,
            )
        )
    return out
