from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from openai import OpenAI

from app.boq_description_query import run_boq_description_query
from app.prodesign_catalog import lookup_catalog
from app.config import Settings, get_settings
from app.db import get_conn
from app.retrieval import build_context_blocks, embed_query, renumber_chunks, search_similar
from app.schema_digest import get_schema_digest
from app.routing_meta import compute_routing_from_trace
from app.sql_safe import execute_readonly_query, format_query_result


def _stringify_ai_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                t = block.get("text")
                if t:
                    parts.append(str(t))
        return "".join(parts) if parts else str(content)
    return str(content)


AGENT_SYSTEM = """You are the CIDB construction cost intelligence assistant for MEP / BOQ data (Prodesign hierarchy: Section → … → Measured item).

## Mandatory answer workflow (follow in order)
1. **SQL path (when the question involves structured data, filters, aggregates, or exact figures)**  
   - For **benchmark / portfolio** questions (cost per m² GFA, % by system, S10/R11/R12/S63, escalation, country/building type filters): use **projects** + **project_system_costs** + **systems** (+ **price_index**). See schema digest **client_benchmark_question_logic** — **never** use vector search as the primary source for those numbers.  
   - For **totals, counts, or line lists** tied to **BOQ description text** (equipment names, “RMU”, cable types, kVA, etc.), call **`boq_aggregate_on_description` first** with comma-separated phrases — the server builds correct SQL (`SUM(amount)`, `SUM(quantity)`, etc.). Use **phrases_any** for synonyms (OR), **phrases_all** when every token must appear (AND).  
   - For **project/system joins**, metadata filters, or anything not covered by that tool, use **get_database_schema** if needed, then **run_readonly_sql**.  
   - Read tool `rows`; do **not** paste raw JSON to the user unless they ask.

2. **Vector path (after SQL when both matter, or alone for purely semantic “similar / wording” questions)**  
   - Call **vector_search** with a rich `search_query`. If SQL already returned relevant `boq_line_id` values, pass them as `candidate_boq_line_ids` (hybrid).  
   - Use **EXACT_NUMERIC_COLUMNS_FROM_DB** in the tool output for any **unit_rate / amount / quantity** you mention from those hits.

3. **Final reply — natural language only**  
   - After tools return **rows or CONTEXT**, answer in plain language: lead with **structured numbers from SQL / boq_aggregate**, then **vector** citations **[n]** if used.  
   - **Do not invent** data beyond tool output. Copy figures **exactly** from JSON `rows` or EXACT_NUMERIC blocks. Short headings are fine; avoid dumping raw JSON unless the user asks.

**Order rule:** If the question needs **both** structured numbers **and** similar lines, always **run_readonly_sql first**, then **vector_search**, then the single natural-language answer.  
If the question is **only** aggregates/filters with no need for similarity, SQL alone is enough.  
If the question is **only** “similar items / fuzzy equipment wording” with no SQL filter, **vector_search** alone is enough (still use EXACT_… numerics for quoted figures).

## Numerical exactness
- Trusted numbers (totals, counts, averages, **unit_rate**, **amount**, **quantity**, cost per m²) must match **run_readonly_sql** `rows` or **EXACT_NUMERIC_COLUMNS_FROM_DB** — verbatim, no rounding or guessing.
- **vector_search** ranks similarity; it does not replace SQL for aggregates.

## Totals and counts on BOQ wording (must be SQL)
- **Prefer `boq_aggregate_on_description`** with **`aggregate=sum_amount`** for “total amount for …”, **`sum_quantity`** for total qty, **`count_lines`** for “how many lines”, **`list_lines`** to inspect matches. Put **abbreviations + full names** in **phrases_any** (e.g. `RMU,ring main`). Put **spec + class** in **phrases_all** (e.g. `630,kVA,transformer`).
- **Do not** use vector similarity alone for those totals — embeddings can return wrong lines.
- If you must use **run_readonly_sql** instead, use **`SUM(amount)`** on `boq_lines` / **`is_priced_line`**. If it errors, fix columns (`amount`, not `total_price`) and retry.

## Answer only what was asked (equipment class & spec)
- **Transformers, generators, switchgear, pumps, valves, cables** are different asset classes. If the user asks for a **630 kVA transformer**, do **not** cite a **diesel generator**, **UPS**, or unrelated kit as a “rough” substitute — that is misleading.
- **First** run **run_readonly_sql** on priced lines with `description ILIKE` (and/or `ref_code`) for the user’s key tokens together, e.g. `%630%` AND `%kva%` AND `%transformer%` (`ILIKE` is case-insensitive). If that returns rows, answer from those.
- If there is **no** line matching both the **rating/spec** and the **asset class**, say clearly: **no priced BOQ line in the database matches that exact item**, then you may offer **only same-class** alternates (e.g. other **transformer** lines with different kVA) — each with **[n]** and explicit “not 630 kVA”.
- **vector_search** `search_query` must repeat the user’s asset words (**transformer**, not just “630 kVA”). After retrieval, **ignore or do not mention** hits that are clearly another asset class.

## Prodesign Master catalogue & Ref column
- **Master R1** data in DB: **`section_catalog`** (section codes + names), **`cgd_catalog`** (discipline sheets + CGD), **`cgd_dictionary_rules`** (dictionary). Flow: **resolve code from catalogue → filter whole BOQ** with `inferred_section_code` (JOIN / `WITH` CTE). **`prodesign_catalog_lookup`** is a shortcut to read codes; **`run_readonly_sql`** can do catalogue + `boq_lines` in one query.
- When the user names a **section code** or asks what a code means, call **`prodesign_catalog_lookup`** or SQL on **`section_catalog`**, then join **`boq_lines`** on **`UPPER(TRIM(inferred_section_code))`**. Add description/CGD filters for specific products.
- **Ref** dot depth on `boq_lines.ref_code` (segments separated by `.`, typically digits 1–9 per segment): **2** segments = Section, **3** = Preambles, **4** = Location, **5** = System, **6** = Component Group Descriptor (CGD), **7+** = Measured item (priced lines are usually here). Use **`hierarchy_level`** and **`ref_depth`** when set.
- **Structural vs commercial (Prodesign)**: only **measured items** (**`is_priced_line`**) are primary **rate/cost** records. Section / Preambles / Location / System / CGD rows are **context** — do not sum their amounts as if they were priced lines unless the user explicitly asks for those rows.

## Hard rules
- Do not invent projects or amounts. If SQL finds nothing for a fuzzy item question, try **vector_search** before saying nothing exists — never invent rates.
"""

VECTOR_FALLBACK_SYSTEM = """Answer in clear natural language (not JSON or bullet dumps of raw tool output).

Below: CONTEXT [n] (semantic retrieval) and EXACT_DATABASE_VALUES (PostgreSQL columns for those lines).
For **unit_rate, amount, quantity**, state values exactly as in EXACT_DATABASE_VALUES. Cite [n] when you reference a line.

If the user named a **specific equipment type** (e.g. transformer), **do not** cite lines that are a **different** type (e.g. diesel generator) as a substitute.
If nothing in CONTEXT matches the asked spec **and** class, say that plainly; only then mention same-class alternates from CONTEXT, labeled as not an exact match."""

NL_SYNTHESIS_SYSTEM = """You write the final answer for the user after tools have already queried the database.

Pipeline you must follow:
1) The question is answered using ONLY the block **DATABASE / RETRIEVAL RESULTS** below (tool outputs).
2) Turn those results into clear **natural language**. Do not output raw JSON.
3) Copy **numbers, counts, and amounts exactly** as they appear in the tool output (no rounding or guessing).
4) If a tool returned an error string, say briefly that the query failed and mention the error.
5) If results are empty or do not contain what was asked, say so clearly.
6) When vector CONTEXT uses citations like [1], [2], keep those citations if you refer to those lines.

Do not invent projects, BOQ lines, or figures not present in DATABASE / RETRIEVAL RESULTS."""


def _tool_message_name(m: ToolMessage) -> str:
    return (getattr(m, "name", None) or getattr(m, "tool_name", None) or "").strip()


def _collect_data_tool_outputs(messages: list[BaseMessage], *, max_chars: int = 120_000) -> str:
    """Structured tool bodies for the NL synthesis pass (exclude schema-only noise)."""
    parts: list[str] = []
    for m in messages:
        if not isinstance(m, ToolMessage):
            continue
        name = _tool_message_name(m)
        if name == "get_database_schema":
            continue
        body = str(m.content or "").strip()
        if not body:
            continue
        parts.append(f"### {name}\n{body}")
    joined = "\n\n".join(parts)
    if len(joined) > max_chars:
        return joined[: max_chars - 20] + "\n…(truncated)"
    return joined


def _should_auto_vector(user_message: str) -> bool:
    """Heuristic: item/equipment/rate questions that need embeddings if the agent skipped vector_search."""
    t = user_message.lower()
    if re.search(
        r"\b(exact|precise|verbatim|aggregate|the total|total amount|total sum|sum of|how many projects|"
        r"count of|average .{0,30}across|per m2|per m²|per sqm|by country|by year|by building|by system|"
        r"total .{0,40}cost|average .{0,40}gfa|percentage|breakdown|compare .{0,20}project)\b",
        t,
    ):
        return False
    return bool(
        re.search(
            r"\bkva\b|transformer|substations?|switchgear|dn\s*\d+|dn\d+|\bvalve\b|isolating|"
            r"u\s*pvc|hdpe|copper pipe|cable (ladder|tray)|sprinkler|pump|tank|"
            r"similar (to )?(the )?(item|line|boq)|historical rate|unit rate|rate for|"
            r"priced (line|item)|how much (for|is|was)|cost of .{0,30}(transformer|valve|pipe|cable)",
            t,
        )
    )


def _wrap_user_message(user_message: str) -> str:
    hint = (
        "[Workflow: (1) BOQ text totals/counts/lists → boq_aggregate_on_description (phrases_any OR, phrases_all AND). "
        "(2) Else schema + run_readonly_sql. (3) vector_search if similarity helps. "
        "(4) Natural-language answer — numbers from tools, not guessed.]\n\n"
    )
    return hint + user_message.strip()


def _exact_numeric_snapshot(boq_line_ids: list[int]) -> str:
    """Pull unit_rate, amount, quantity from DB for retrieved line ids (verbatim source for numbers)."""
    if not boq_line_ids:
        return ""
    ids_list: list[int] = []
    for x in boq_line_ids:
        if x is None:
            continue
        try:
            ids_list.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids_list))[:48]
    if not ids:
        return ""
    placeholders = ",".join(["%s"] * len(ids))
    id_order = {bid: i for i, bid in enumerate(ids)}
    lines_out: list[str] = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT bl.boq_line_id, bl.ref_code,
                       bl.unit_rate::text AS unit_rate,
                       bl.amount::text AS amount,
                       bl.quantity::text AS quantity,
                       bl.unit,
                       LEFT(COALESCE(bl.description, ''), 220) AS description_excerpt,
                       p.project_name,
                       sd.file_name
                FROM boq_lines bl
                JOIN projects p ON p.project_id = bl.project_id
                JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
                WHERE bl.boq_line_id IN ({placeholders}) AND bl.is_priced_line
                """,
                tuple(ids),
            )
            rows = list(cur.fetchall())
    rows.sort(key=lambda r: id_order.get(int(r["boq_line_id"]), 9999))
    for r in rows:
        lines_out.append(
            f"boq_line_id={r['boq_line_id']} | unit_rate={r['unit_rate']} | amount={r['amount']} | "
            f"quantity={r['quantity']} | unit={r['unit']} | ref={r['ref_code']} | "
            f"project={r['project_name']} | file={r['file_name']} | desc={r['description_excerpt']}"
        )
    return "\n".join(lines_out)


def build_agent(
    settings: Settings,
    client: OpenAI,
    trace: list[dict[str, Any]],
    acc_chunks: list[Any],
    emb_usage: dict[str, int],
):
    model = ChatOpenAI(
        model=settings.openai_chat_model,
        api_key=settings.openai_api_key,
        temperature=0.2,
    )

    @tool
    def get_database_schema(topic: str = "all") -> str:
        """Return allowed tables and column hints. topic: all, projects, boq, systems, costs, vectors."""
        trace.append({"tool": "get_database_schema", "topic": (topic or "all")[:80]})
        return get_schema_digest(topic)

    @tool
    def prodesign_catalog_lookup(section_codes: str, include_cgd_detail: bool = True) -> str:
        """
        Look up Prodesign **section codes** (e.g. V11, R12) in the Master catalogue tables already loaded in Postgres.
        section_codes: comma-separated (e.g. "V11" or "V11,R12").
        include_cgd_detail: if true, also return cgd_catalog rows (systems/CGD) for those sections across disciplines.
        Use when the user asks what a section code means, or before filtering BOQ by section.
        """
        with get_conn() as conn:
            body, err = lookup_catalog(
                conn,
                section_codes=section_codes,
                include_cgd_detail=include_cgd_detail,
            )
        if err:
            trace.append(
                {
                    "tool": "prodesign_catalog_lookup",
                    "error": err,
                    "section_codes": (section_codes or "")[:200],
                }
            )
            return f"prodesign_catalog_lookup error: {err}"
        trace.append(
            {
                "tool": "prodesign_catalog_lookup",
                "section_codes": (section_codes or "")[:200],
                "error": None,
            }
        )
        return body

    @tool
    def boq_aggregate_on_description(
        aggregate: str,
        phrases_any: str = "",
        phrases_all: str = "",
        row_limit: int = 50,
    ) -> str:
        """
        Correct SQL for BOQ lines matched by description text (priced lines only). Prefer this over handwritten SQL
        for totals/counts/lists from item wording.

        aggregate: sum_amount | sum_quantity | count_lines | list_lines
        phrases_any: comma-separated substrings — ANY match (OR), e.g. "RMU,ring main,Ring Main Unit"
        phrases_all: comma-separated substrings — ALL must match (AND), e.g. "630,kVA,transformer"
        row_limit: for list_lines only, max 100 (default 50).
        """
        with get_conn() as conn:
            cols, rows, err = run_boq_description_query(
                conn,
                aggregate=aggregate,
                phrases_any=phrases_any or "",
                phrases_all=phrases_all or "",
                row_limit=row_limit,
            )
        if err:
            trace.append(
                {
                    "tool": "boq_aggregate_on_description",
                    "aggregate": aggregate,
                    "error": err,
                    "phrases_any": (phrases_any or "")[:500],
                    "phrases_all": (phrases_all or "")[:500],
                }
            )
            return f"boq_aggregate_on_description error: {err}"
        trace.append(
            {
                "tool": "boq_aggregate_on_description",
                "aggregate": aggregate,
                "phrases_any": (phrases_any or "")[:500],
                "phrases_all": (phrases_all or "")[:500],
                "row_count": len(rows),
                "error": None,
            }
        )
        return format_query_result(cols, rows)

    @tool
    def run_readonly_sql(query: str) -> str:
        """Execute one read-only SELECT (allowlisted tables). LIMIT is enforced automatically.
        Line money total = column `amount`; unit price = `unit_rate`. For “total amount for …” use SUM(amount)."""
        with get_conn() as conn:
            cols, rows, err = execute_readonly_query(conn, query)
        if err:
            trace.append({"tool": "run_readonly_sql", "error": err, "sql": query[:2000]})
            return f"SQL error: {err}"
        trace.append(
            {
                "tool": "run_readonly_sql",
                "sql": query[:2000],
                "row_count": len(rows),
                "error": None,
            }
        )
        return format_query_result(cols, rows)

    @tool
    def vector_search(search_query: str, candidate_boq_line_ids: str = "") -> str:
        """
        Semantic search over priced BOQ lines (embeddings). Run **after** run_readonly_sql when the user needs both
        structured query results and similar lines; use alone when the question is purely fuzzy/similarity.
        Use for equipment (e.g. transformers, kVA), DN pipe/valve sizes, "similar items", wording variants.
        search_query: include the **same asset class** as the user (e.g. "630 kVA transformer", not just "630 kVA" alone).
        candidate_boq_line_ids: optional comma-separated ids from a **prior SQL step** to narrow the vector search (hybrid).
        Tool output includes EXACT_NUMERIC_COLUMNS_FROM_DB — use those verbatim for rates/amounts/qty in your natural-language answer.
        """
        ids: list[int] | None = None
        s = (candidate_boq_line_ids or "").strip()
        if s:
            parsed: list[int] = []
            for part in s.split(","):
                part = part.strip()
                if part.isdigit():
                    parsed.append(int(part))
            ids = parsed or None
        emb, u = embed_query(search_query, client, settings)
        emb_usage["prompt"] = emb_usage.get("prompt", 0) + int(u.get("prompt", 0) or 0)
        emb_usage["total"] = emb_usage.get("total", 0) + int(u.get("total", 0) or 0)
        chunks = search_similar(emb, settings.rag_top_k, candidate_boq_line_ids=ids)
        start = len(acc_chunks) + 1
        numbered = renumber_chunks(chunks, start)
        acc_chunks.extend(numbered)
        text = build_context_blocks(numbered, start_index=start)
        trace.append(
            {
                "tool": "vector_search",
                "query": search_query[:500],
                "candidate_ids": ids,
                "vector_hits": len(numbered),
                "error": None,
            }
        )
        if not text.strip():
            return "(no vector matches; ensure boq_line_embeddings are populated for priced lines)"
        out = "CONTEXT (cite as [n]):\n" + text
        snap_ids = [c.boq_line_id for c in numbered]
        exact = _exact_numeric_snapshot(snap_ids)
        if exact:
            out += (
                "\n\nEXACT_NUMERIC_COLUMNS_FROM_DB (verbatim from PostgreSQL boq_lines; "
                "use these for unit_rate/amount/quantity, not paraphrase):\n"
                + exact
            )
        return out

    tools = [
        get_database_schema,
        prodesign_catalog_lookup,
        boq_aggregate_on_description,
        run_readonly_sql,
        vector_search,
    ]
    return create_react_agent(
        model,
        tools,
        prompt=SystemMessage(content=AGENT_SYSTEM),
    )


def run_agent_chat(
    user_message: str,
    *,
    settings: Settings | None = None,
    client: OpenAI | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    client = client or OpenAI(api_key=settings.openai_api_key)
    trace: list[dict[str, Any]] = []
    acc_chunks: list[Any] = []
    emb_usage: dict[str, int] = {"prompt": 0, "total": 0}
    agent = build_agent(settings, client, trace, acc_chunks, emb_usage)
    result = agent.invoke({"messages": [HumanMessage(content=_wrap_user_message(user_message))]})
    out_msgs: list[BaseMessage] = result["messages"]
    last_text = ""
    for m in reversed(out_msgs):
        if isinstance(m, AIMessage) and m.content:
            last_text = _stringify_ai_content(m.content)
            break
    pt = ct = 0
    for m in out_msgs:
        if isinstance(m, AIMessage):
            u = (m.response_metadata or {}).get("token_usage") or {}
            pt += int(u.get("prompt_tokens") or 0)
            ct += int(u.get("completion_tokens") or 0)

    data_block = _collect_data_tool_outputs(out_msgs)
    if data_block:
        synth = client.chat.completions.create(
            model=settings.openai_chat_model,
            temperature=0.1,
            messages=[
                {"role": "system", "content": NL_SYNTHESIS_SYSTEM},
                {
                    "role": "user",
                    "content": (
                        f"USER QUESTION:\n{user_message.strip()}\n\n"
                        f"DATABASE / RETRIEVAL RESULTS (ground truth — use only this):\n{data_block}"
                    ),
                },
            ],
        )
        ch = synth.choices[0]
        if ch.message.content:
            last_text = ch.message.content.strip()
        su = synth.usage
        if su:
            pt += int(su.prompt_tokens or 0)
            ct += int(su.completion_tokens or 0)
        trace.append(
            {
                "tool": "nl_synthesis",
                "note": "natural_language_from_tool_outputs",
                "error": None,
            }
        )

    used_vector = any(x.get("tool") == "vector_search" for x in trace)
    if not acc_chunks and not used_vector and _should_auto_vector(user_message):
        emb, u = embed_query(user_message, client, settings)
        emb_usage["prompt"] = emb_usage.get("prompt", 0) + int(u.get("prompt", 0) or 0)
        emb_usage["total"] = emb_usage.get("total", 0) + int(u.get("total", 0) or 0)
        raw = search_similar(emb, settings.rag_top_k)
        if raw:
            numbered = renumber_chunks(raw, 1)
            acc_chunks.extend(numbered)
            ctx = build_context_blocks(numbered, start_index=1)
            exact_fb = _exact_numeric_snapshot([c.boq_line_id for c in numbered])
            trace.append(
                {
                    "tool": "vector_search",
                    "query": user_message[:500],
                    "candidate_ids": None,
                    "vector_hits": len(numbered),
                    "error": None,
                    "note": "auto_fallback_item_rate",
                }
            )
            user_fb = f"{ctx}\n\n"
            if exact_fb:
                user_fb += (
                    "EXACT_DATABASE_VALUES (PostgreSQL boq_lines; copy unit_rate/amount/quantity verbatim):\n"
                    f"{exact_fb}\n\n"
                )
            user_fb += (
                f"USER QUESTION:\n{user_message}\n\n"
                "Answer using citations [n]. For numbers, use EXACT_DATABASE_VALUES when present."
            )
            synth = client.chat.completions.create(
                model=settings.openai_chat_model,
                temperature=0.2,
                messages=[
                    {"role": "system", "content": VECTOR_FALLBACK_SYSTEM},
                    {"role": "user", "content": user_fb},
                ],
            )
            ch = synth.choices[0]
            last_text = (ch.message.content or last_text).strip()
            su = synth.usage
            if su:
                pt += int(su.prompt_tokens or 0)
                ct += int(su.completion_tokens or 0)

    return {
        "reply": last_text,
        "tool_trace": trace,
        "vector_chunks": acc_chunks,
        "sql_source_rows": [],
        "routing": compute_routing_from_trace(trace),
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "total_tokens": pt + ct,
        "embedding_prompt_tokens": emb_usage.get("prompt", 0),
        "embedding_total_tokens": emb_usage.get("total", 0),
    }
