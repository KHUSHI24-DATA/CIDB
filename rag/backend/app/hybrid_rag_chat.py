"""
One user question → PostgreSQL structured query (sql_first pipeline) + pgvector search → single LLM answer.

Enabled by default via ``Settings.rag_hybrid`` (``CIDB_RAG_HYBRID``). Set to ``0`` for legacy agent-only / sql-only routing.
"""
from __future__ import annotations

from typing import Any

from openai import OpenAI

from app.boq_line_snapshot import exact_numeric_snapshot_for_ids
from app.config import Settings, get_settings
from app.retrieval import (
    build_context_blocks,
    embed_query,
    renumber_chunks,
    rerank_chunks_by_primary_dimension,
    search_similar,
)
from app.routing_meta import compute_routing_from_trace
from app.sql_first_chat import run_sql_first_pipeline

HYBRID_ANSWER_SYSTEM = """You are the CIDB construction cost assistant for MEP / BOQ data (Prodesign hierarchy: Section → Preambles → Location → System → CGD → Measured item).

You receive two evidence sources for ONE user question:

1) **DB_RESULT_JSON** — read-only PostgreSQL result. All **numeric** answers (costs, rates, qty, counts, averages) must match this **exactly**.
2) **VECTOR_CONTEXT** — semantically similar **priced** BOQ lines. Each block starts with **[n]**.

Rules:
- **Exact costs**: totals, sums, **unit_rate**, **amount**, **quantity**, **averages per m²**, **% splits by system**, **benchmarks** → **only DB_RESULT_JSON**. Never override SQL numbers with vector similarity.
- **Prodesign**: only **measured items** (**is_priced_line**) are primary commercial records; structural rows (preambles, headings) provide context — if JSON includes them, label them as non-priced context when relevant.
- **VECTOR_CONTEXT**: use for scope wording, inclusions, similar equipment, or when SQL **row_count** is 0 (state SQL found no rows; vectors are **similar candidates**, not guaranteed matches). Cite **[n]** when you use a vector line.
- **Quantity vs rate**: **quantity** is the **Qty** field (e.g. metres, nr). **unit_rate** is price per unit. Do **not** say an item is “priced at 24 metres” — say **quantity is 24** (with **unit** m) if that is what the row shows.
- **Shape / type keywords**: if the user asks for **circular** (or **rectangular**, **GMS**, a **size**), only cite vector lines that **match those words** in the description. If all top hits are **rectangular** but the user asked **circular**, say there is **no circular match** in the retrieved lines; do not pass off rectangular items as answering a circular query.
- **WxH dimensions** (e.g. 600×600, 200 x 100): only treat a VECTOR_CONTEXT block as answering that size if the **Description** line contains that **same** WxH (spacing / × may differ). If the user asked **200×100** but no line contains **200** and **100** as that pair, say **no line at that size** was retrieved; you may cite **other sizes** only as **not** matching the asked dimensions, with their **[n]** and **exact quantities from EXACT_VECTOR_LINE_VALUES**.
- **EXACT_VECTOR_LINE_VALUES** (when present): **authoritative** for **quantity**, **unit**, **unit_rate**, **amount**, **ref_code**, **project**, **file** for each **boq_line_id**. Copy numbers **verbatim** from this block when you cite **[n]** — never guess or round. If VECTOR_CONTEXT and EXACT_VECTOR_LINE_VALUES disagree on a number, **trust EXACT_VECTOR_LINE_VALUES**.
- **One best line for “the” quantity**: if several lines share the same description and size, prefer **one** row (highest vector rank **[1]**) or state that **multiple BOQ lines** exist with different refs/projects and list them briefly with **[n]**.
- **Provenance**: when JSON has **source_file**, **sheet_name**, **excel_row**, state them for SQL-backed facts so the user can open the workbook.
- If **DB_RESULT_JSON** shows an **SQL error** or empty rows but vectors are used, say clearly that **structured SQL did not return data** and the answer is **from similarity search only**.
- Do not invent project metadata (year, GFA, country) — only use fields present in JSON or vector blocks.
- Concise natural language; do not paste raw JSON."""


def run_hybrid_rag_chat(
    user_message: str,
    *,
    settings: Settings | None = None,
    client: OpenAI | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    client = client or OpenAI(api_key=settings.openai_api_key)
    msg = user_message.strip()

    pipe = run_sql_first_pipeline(msg, settings=settings, client=client)
    pt = int(pipe["prompt_tokens"])
    ct = int(pipe["completion_tokens"])
    trace: list[dict[str, Any]] = list(pipe["tool_trace"])

    emb, emb_u = embed_query(msg, client, settings)
    emb_pt = int(emb_u.get("prompt", 0) or 0)
    emb_tot = int(emb_u.get("total", 0) or emb_pt)
    prefetch_k = min(max(settings.rag_top_k * 3, settings.rag_top_k), 48)
    raw_chunks = search_similar(emb, prefetch_k, candidate_boq_line_ids=None)
    reranked = rerank_chunks_by_primary_dimension(raw_chunks, msg)
    numbered = renumber_chunks(reranked[: settings.rag_top_k], 1)
    vec_text = build_context_blocks(numbered, start_index=1)
    exact_vec = exact_numeric_snapshot_for_ids([c.boq_line_id for c in numbered])

    trace.append(
        {
            "tool": "vector_search",
            "query": msg[:500],
            "candidate_ids": None,
            "vector_hits": len(numbered),
            "error": None,
        }
    )

    vec_section = (
        vec_text.strip()
        if vec_text.strip()
        else "(no vector matches; BOQ embeddings may be empty or unrelated.)"
    )

    exact_section = (
        f"EXACT_VECTOR_LINE_VALUES (trust these numbers for cited lines):\n{exact_vec}\n\n"
        if exact_vec.strip()
        else ""
    )
    user_block = (
        f"QUESTION:\n{msg}\n\n"
        f"DB_RESULT_JSON:\n{pipe['payload']}\n\n"
        f"{exact_section}"
        f"VECTOR_CONTEXT:\n{vec_section}\n\n"
        "Answer in plain language."
    )

    if not pipe["ok"] and pipe.get("error_kind") == "sql_exec":
        user_block = (
            f"QUESTION:\n{msg}\n\n"
            f"DB_RESULT_JSON: (SQL failed — {pipe.get('exec_err') or pipe.get('reply_hint')})\n\n"
            f"{exact_section}"
            f"VECTOR_CONTEXT:\n{vec_section}\n\n"
            "Answer using vector context where possible; state that structured SQL could not run."
        )

    r = client.chat.completions.create(
        model=settings.openai_chat_model,
        temperature=0,
        messages=[
            {"role": "system", "content": HYBRID_ANSWER_SYSTEM},
            {"role": "user", "content": user_block},
        ],
    )
    ch = r.choices[0]
    ans = (ch.message.content or "").strip()
    su = r.usage
    p_s = int((su.prompt_tokens if su else 0) or 0)
    c_s = int((su.completion_tokens if su else 0) or 0)

    sql_rows = list(pipe.get("sql_source_rows") or []) if pipe.get("ok") else []

    return {
        "reply": ans,
        "tool_trace": trace,
        "vector_chunks": numbered,
        "sql_source_rows": sql_rows,
        "routing": compute_routing_from_trace(trace),
        "prompt_tokens": pt + p_s,
        "completion_tokens": ct + c_s,
        "total_tokens": pt + ct + p_s + c_s,
        "embedding_prompt_tokens": emb_pt,
        "embedding_total_tokens": emb_tot,
        "hybrid": True,
    }
