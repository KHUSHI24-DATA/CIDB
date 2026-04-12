"""
Question → one SELECT (from LLM + query_schema.md) → execute → natural language from exact rows.

- Env ``CIDB_RAG_SQL_FIRST=1``: always this path (SQL only, no vector).
- Default chat path: ``CIDB_RAG_HYBRID=1`` (see ``hybrid_rag_chat``) runs this pipeline **and** pgvector, then one combined answer.
- When hybrid is off: ``chat_service`` may use this alone for totals/rates/units/counts
  (see ``chat_routing.should_prefer_sql_first``) unless ``CIDB_RAG_AUTO_SQL_FIRST=0``.

``run_sql_first_pipeline`` exposes SQL execution + enriched rows without the final NL step (for hybrid).
"""
from __future__ import annotations

import json
import re
from typing import Any

from openai import OpenAI

from app.config import Settings, get_settings
from app.db import get_conn
from app.routing_meta import compute_routing_from_trace
from app.prodesign_ref import citation_hierarchy_fields
from app.schema_digest import get_query_schema_for_sql_first
from app.sql_safe import execute_readonly_query, format_query_result, validate_and_cap_sql


def _col_ci(cols: list[str], target: str) -> str | None:
    tl = target.lower()
    for c in cols:
        if c.lower() == tl:
            return c
    return None


def _parse_int_id(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(str(v).strip()))
        except (TypeError, ValueError):
            return None


def enrich_boq_sources(
    conn,
    cols: list[str],
    rows: list[dict[str, Any]],
    *,
    max_citations: int = 25,
    max_fetch_ids: int = 120,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    For query results that include boq_line_id, join source_documents in-process so the
    model and UI get workbook file, sheet, and Excel row.

    Returns:
      - sql_source_rows: ordered unique lines for API citations (up to max_citations).
      - rows_for_llm: first 50 result rows with source_file, sheet_name, excel_row added when known.
    """
    id_col = _col_ci(cols, "boq_line_id")
    if not id_col or not rows:
        return [], rows[:50]

    ordered_unique: list[int] = []
    seen: set[int] = set()
    for r in rows:
        bid = _parse_int_id(r.get(id_col))
        if bid is None or bid in seen:
            continue
        seen.add(bid)
        ordered_unique.append(bid)
        if len(ordered_unique) >= max_fetch_ids:
            break

    if not ordered_unique:
        return [], rows[:50]

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT bl.boq_line_id, p.project_name, sd.file_name AS source_file, bl.sheet_name,
                   bl.excel_row, bl.ref_code, bl.description, bl.inferred_section_code,
                   bl.hierarchy_level,
                   CASE
                       WHEN bl.ref_code IS NULL OR trim(bl.ref_code) = '' THEN NULL::integer
                       ELSE array_length(string_to_array(trim(bl.ref_code), '.'), 1)
                   END AS ref_depth
            FROM boq_lines bl
            JOIN projects p ON p.project_id = bl.project_id
            JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
            WHERE bl.boq_line_id = ANY(%s::bigint[])
            """,
            (ordered_unique,),
        )
        fetched = cur.fetchall()

    by_id: dict[int, dict[str, Any]] = {}
    for rec in fetched:
        bid = int(rec["boq_line_id"])
        rd = rec.get("ref_depth")
        depth_i = int(rd) if rd is not None else None
        hier = citation_hierarchy_fields(
            rec.get("hierarchy_level"),
            rec.get("ref_code"),
            ref_depth=depth_i,
        )
        by_id[bid] = {
            "boq_line_id": bid,
            "project_name": rec.get("project_name"),
            "source_file": rec.get("source_file"),
            "sheet_name": rec.get("sheet_name"),
            "excel_row": rec.get("excel_row"),
            "ref_code": rec.get("ref_code"),
            "description": rec.get("description"),
            "inferred_section_code": rec.get("inferred_section_code"),
            **hier,
        }

    cite: list[dict[str, Any]] = []
    for bid in ordered_unique:
        if bid in by_id:
            cite.append(by_id[bid])
        if len(cite) >= max_citations:
            break

    llm_rows: list[dict[str, Any]] = []
    for r in rows[:50]:
        rd = dict(r)
        bid = _parse_int_id(rd.get(id_col))
        if bid is not None and bid in by_id:
            s = by_id[bid]
            rd.setdefault("source_file", s.get("source_file"))
            rd.setdefault("sheet_name", s.get("sheet_name"))
            rd.setdefault("excel_row", s.get("excel_row"))
            rd.setdefault("hierarchy_level", s.get("hierarchy_level"))
            rd.setdefault("ref_depth", s.get("ref_depth"))
            rd.setdefault("ref_level_label", s.get("ref_level_label"))
        llm_rows.append(rd)

    return cite, llm_rows

def _normalize_question_for_sql(question: str) -> str:
    """Make dimension and spacing ASCII-friendly for LLM SQL and ILIKE fallback."""
    s = question.strip()
    s = s.replace("\u00d7", " x ")  # ×
    s = s.replace("\u2715", " x ")
    s = s.replace("\u2716", " x ")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


_STOPWORDS = frozenset(
    """
    what the is are was were be been being a an to of in on at by for as if or and not no
    this that these those it its from with have has had do does did can could should would
    may might must will shall about into onto than then them they their there here which who
    how when where why each any all both few more most other some such only own same so than
    too very just also back even still well
    rate rates price prices cost costs unit units amount amounts total totals sum quantity quantities
    qty number numbers count many much per meter metres meters metre cm kg
    tell please give show list find get need want know use used using question answer return
    matching matched rows row data database table sql boq line lines item items project projects
    type size sized nominal
    """.split()
)


def _extract_search_tokens(question: str) -> list[str]:
    """Short alphanumeric tokens from the user question (for fallback ILIKE on BOQ text)."""
    qn = _normalize_question_for_sql(question).lower()
    q = re.sub(r"[^\w\s]", " ", qn)
    raw = re.findall(r"[a-z]{3,}|\d{2,}", q)
    seen: set[str] = set()
    out: list[str] = []
    for w in raw:
        if w in _STOPWORDS or w in seen or len(w) > 24:
            continue
        seen.add(w)
        out.append(w)
        if w.endswith("s") and len(w) >= 5 and not w.endswith("ss"):
            st = w[:-1]
            if st not in seen and st not in _STOPWORDS and len(st) >= 3:
                seen.add(st)
                out.append(st)
    for a, b in re.findall(r"\b(\d{2,4})\s*x\s*(\d{2,4})\b", qn):
        compound = f"{a}x{b}"
        if compound not in seen and re.match(r"^[a-z0-9]+$", compound):
            seen.add(compound)
            out.append(compound)
    return out


def _primary_dimension_sql_clause(question: str, blob_sql: str) -> str | None:
    """Require description to match WxH (425x300, 600 x 600, 600×600 in Excel, etc.)."""
    qn = _normalize_question_for_sql(question).lower()
    m = re.search(r"\b(\d{2,4})\s*x\s*(\d{2,4})\b", qn)
    if not m:
        return None
    a, b = m.group(1), m.group(2)
    ea, eb = a.replace("'", "''"), b.replace("'", "''")
    times = "\u00d7"
    # lower(blob) still matches × in literals; cover spaced/unspaced × and ascii x
    return (
        f"({blob_sql} LIKE '%{ea} x {eb}%' OR {blob_sql} LIKE '%{ea}x{eb}%' "
        f"OR {blob_sql} LIKE '%{ea}{times}{eb}%' OR {blob_sql} LIKE '%{ea} {times} {eb}%')"
    )


def _dimension_led_fallback_sql(question: str) -> str | None:
    """
    When the LLM SQL fails or returns nothing: priced lines matching primary WxH
    (and optional product hints) — avoids parse errors leaving hybrid with no SQL rows.
    """
    qn = _normalize_question_for_sql(question).lower()
    blob = "lower(coalesce(bl.description, '') || ' ' || coalesce(bl.wbs_cgd_heading, ''))"
    dim_clause = _primary_dimension_sql_clause(question, blob)
    if not dim_clause:
        return None
    product_clauses: list[str] = []
    for word in (
        "grille",
        "diffuser",
        "linear",
        "return",
        "exhaust",
        "supply",
        "plenum",
        "damper",
    ):
        if word in qn:
            w = word.replace("'", "''")
            product_clauses.append(f"{blob} LIKE '%{w}%'")
    if product_clauses:
        wh = f"({dim_clause}) AND ({' OR '.join(product_clauses)})"
    else:
        wh = dim_clause
    sql = f"""
SELECT bl.boq_line_id, bl.ref_code, bl.unit_rate, bl.quantity, bl.unit,
       bl.description, bl.wbs_cgd_heading, bl.inferred_section_code, bl.is_priced_line,
       p.project_name, sd.file_name AS source_file, bl.sheet_name, bl.excel_row
FROM boq_lines bl
JOIN projects p ON p.project_id = bl.project_id
JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
WHERE bl.is_priced_line AND ({wh})
ORDER BY bl.boq_line_id
LIMIT 80
""".strip()
    ok, err, _ = validate_and_cap_sql(sql)
    return sql if ok else None


def _keyword_fallback_select_sql(
    question: str, *, mode: str = "and", priced_only: bool = True
) -> str | None:
    """
    Build a safe SELECT when the LLM query returns 0 rows.
    mode 'and': all tokens must appear somewhere in description or wbs_cgd_heading (strict).
    mode 'or': any token matches (looser, last resort).
    priced_only: if False, include non-priced structural lines that still mention the tokens (for debugging / “line exists but no rate”).
    """
    tokens = _extract_search_tokens(question)
    blob = "lower(coalesce(bl.description, '') || ' ' || coalesce(bl.wbs_cgd_heading, ''))"
    dim_clause = _primary_dimension_sql_clause(question, blob)
    # Prefer longer / more specific tokens first; cap count so AND is not impossible.
    use = sorted(set(tokens), key=len, reverse=True)[:5]
    parts: list[str] = []
    for t in use:
        if not re.match(r"^[a-z0-9]+$", t):
            continue
        esc = t.replace("'", "''")
        parts.append(f"{blob} LIKE '%{esc}%'")
    joiner = " AND " if mode == "and" else " OR "
    if len(parts) >= 2:
        wh = joiner.join(parts)
        if dim_clause:
            wh = f"({wh}) AND ({dim_clause})"
    elif dim_clause:
        wh = dim_clause
    else:
        return None
    priced_filter = "bl.is_priced_line AND " if priced_only else ""
    sql = f"""
SELECT bl.boq_line_id, bl.ref_code, bl.unit_rate, bl.quantity, bl.unit,
       bl.description, bl.wbs_cgd_heading, bl.inferred_section_code, bl.is_priced_line,
       p.project_name, sd.file_name AS source_file, bl.sheet_name, bl.excel_row
FROM boq_lines bl
JOIN projects p ON p.project_id = bl.project_id
JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
WHERE {priced_filter}({wh})
ORDER BY bl.is_priced_line DESC, bl.boq_line_id
LIMIT 80
""".strip()
    ok, err, _ = validate_and_cap_sql(sql)
    return sql if ok else None

SQL_FIRST_SYSTEM = """You write one PostgreSQL SELECT that answers the user's question with exact data from the database.

Pipeline (always): user question → one SELECT → database returns rows → (separately) those rows are explained in natural language. Your job is only the SELECT.

Output rules:
- Output ONLY the SQL. No markdown, no ``` code fences, no commentary.
- Exactly one statement: SELECT or WITH … SELECT only.
- Use ONLY tables/views described in SCHEMA below.
- BOQ line money: use columns **amount** (line total) and **unit_rate** (unit price). Columns **total_price** and **line_total** do NOT exist.
- When summing priced BOQ items: filter **is_priced_line = true** (table boq_lines, alias bl).
- Prefer clear column aliases (e.g. total_amount, unit_rate) in the result.
- When selecting from **boq_lines** (alias **bl**), include traceability: **JOIN source_documents sd ON sd.source_document_id = bl.source_document_id** and select **sd.file_name** (as source_file), **bl.sheet_name**, **bl.excel_row** whenever you return BOQ detail rows (not needed for bare aggregates with no line ids).

TEXT MATCHING (BOQ wording often differs from the user’s phrase):
- Search **both** `bl.description` **and** `bl.wbs_cgd_heading` with **OR**: e.g. `(bl.description ILIKE '%feeder%' OR bl.wbs_cgd_heading ILIKE '%feeder%')`.
- **Dimensions in SQL strings**: use ASCII **x** only (e.g. `%425 x 300%`, `%600x600%`). Do **not** put the Unicode **×** character inside SQL string literals — it can break parsing.
- Ratings: allow **'1000'** and **'1,000'** in separate OR branches; **kVA** / **KVA** are covered by case-insensitive ILIKE.
- If strict AND on many tokens would likely miss rows (wording differs in Excel), use **catalogue join + OR on description/wbs_cgd_heading** (see below).

PRODESIGN MASTER CATALOGUE R1 (already loaded into Postgres — use it before BOQ when relevant):
- **section_catalog** = sheet *New list of sections* (discipline, **section_code** e.g. V11, **section_name**, scope).
- **cgd_catalog** = sheets *Plumbing / Mechanical / Electrical catalogue* (same **section_code**, systems, **cgd_code**, CGD text).
- **cgd_dictionary_rules** = *CDG Dictionary* (rules per CGD code).
- When the user names a **section by title** (e.g. “high-voltage power supply”) or you need the **official code**, query **section_catalog** / **cgd_catalog** to get **section_code** (and CGD fields if needed), then filter **boq_lines** with:
  **UPPER(TRIM(bl.inferred_section_code)) = UPPER(TRIM(catalog.section_code))** (or IN (subquery)).
- Put “lookup catalogue → apply code to BOQ” in **one** query using **WITH** (CTE): first CTE selects codes from the catalogue, second part JOINs **boq_lines**. That way you follow: **find product/section code in master data → search all BOQ lines with that code**.
- **cgd_catalog** rows are the catalogue “index” for systems/CGD: use **cgd_code**, **functional_order**, **cgd_description**, **system_name**. Join to **boq_lines** on **section_code** = **inferred_section_code**, then narrow by overlapping text on **description** / **wbs_cgd_heading** / catalogue text.

CRITICAL — rated equipment (transformers, kVA, generators, bus coupler, RMU, etc.):
- **Total amount for "500 kVA transformer"** means SUM(amount) only on rows where **all** of these hold (AND, not OR):
  description ILIKE '%500%' AND description ILIKE '%kVA%' AND description ILIKE '%transformer%' (and is_priced_line).
  Using OR or omitting the kVA/rating will sum **every** transformer and produce a huge wrong total.
- **Rate for a named item** (e.g. bus coupler): match **description OR wbs_cgd_heading** for keywords. Example pattern:
  `WHERE bl.is_priced_line AND ((bl.description ILIKE '%bus%' OR bl.wbs_cgd_heading ILIKE '%bus%') AND (bl.description ILIKE '%coupler%' OR bl.wbs_cgd_heading ILIKE '%coupler%'))`
  Do not SUM unrelated cubicles unless the user explicitly asks for a **total across all** such lines.

CRITICAL — unit for a named material (e.g. insulating mats):
- SELECT unit, description, ref_code FROM boq_lines WHERE is_priced_line
  AND description ILIKE '%insulat%' AND description ILIKE '%mat%' LIMIT 30.
  Answer with the **unit** column from the row that best matches the product name; do not guess m vs m².

CRITICAL — grilles, diffusers, ducts with **WxH sizes** (e.g. 600×600, 200 x 100 mm):
- AND a **size filter** on **description** / **wbs_cgd_heading**: at minimum `ILIKE '%WxH%'` and `ILIKE '%WxH%'` with **spaces** and **without** (e.g. `%600 x 600%` OR `%600x600%`). Workbooks may use a Unicode multiply sign between digits — add `OR ILIKE` with that same pair of numbers and × if you output it as a single character in the literal.
- For **“quantity of … (size)”**: return **per-line** `quantity`, `unit`, `ref_code`, `description` (and joins for file/sheet/row). Use **`SUM(quantity)`** only when the user explicitly wants **one number across all projects/lines**.

PRODESIGN STANDARD IN CIDB (structural vs commercial — do not confuse):
- **Structural rows**: Section, Preambles, Location, System, CGD — context only; **not** primary rate benchmarks. Use **hierarchy_level**, **is_structural_row**, **ref_depth**, **parent_ref**, **section_ref**, **location_ref**, **system_ref**, **cgd_ref** when the user asks about hierarchy, scope, or “what level is this?”. Do **not** SUM **amount** across structural-only rows unless explicitly asked for non-priced headings.
- **Commercial / price-bearing**: **Measured items** → **is_priced_line = true** (and **is_commercial_row** when populated). All **totals, averages, unit_rate, amount, quantity** for cost questions must come from **priced** rows unless the question is purely interpretive (preambles text).
- **Ref** is the structural key: **ref_depth** = number of dot segments in **ref_code**. Hierarchy level follows the fixed Prodesign depth model (align **hierarchy_level** when present).
- **Retrieval / filtering order**: (1) **projects** metadata (country, building_type, project_year, gfa_m2, …) and **section** / **system** keys when relevant; (2) **boq_lines** text + catalogue joins; treat semantic / vector context as supportive, not a substitute for aggregates.
- **Master catalogue** (**section_catalog**, **cgd_catalog**, **cgd_dictionary_rules**) is governed vocabulary — resolve codes there; never invent section/CGD codes.

CIDB PHASE 1 (SQL) — typical table mapping:
- Cost per m², by country/year/building type → **projects** JOIN **project_system_costs** / rollups; **price_index** for normalization when asked.
- System totals / compare systems → **systems** + **project_system_costs** + **projects**.
- Item rates, line lists, “what is the rate for …” → **boq_lines** + **projects** + **source_documents** (file_name, sheet, excel_row).

CLIENT BENCHMARK & ESTIMATING QUESTIONS (see SCHEMA section **client_benchmark_question_logic**):
- Questions like **typical cost per m² GFA**, **% split by system**, **S10/R11/R12/S63 totals**, **storey filters**, **escalation to current year**, **per site area**, **DN/material averages**, **densities** (valves per floor, heads per m²) → **always SQL** on **projects**, **project_system_costs**, **systems**, **price_index**, **boq_lines** (and Phase 2 masters). **Do not** substitute vector search for these aggregates.
- Map **“plumbing”** / **“sprinkler”** / **“drainage”** to **systems** rows (**system_code**, **system_name**, **system_group**) with explicit filters; if ambiguous, list matching systems from **systems** then aggregate.
- When **price_index** or tagging columns are empty, return available facts and **state the limitation** (no silent escalation or fake breakdown).

SCHEMA:

"""

SQL_FIRST_BROADEN_USER = """Your SELECT executed but returned **0 rows** (no matching data).

SQL used:
{sql}

USER QUESTION:
{question}

Write ONE **broader** SELECT (still one statement, read-only).

1. **Catalogue “index” (Prodesign R1 in DB):** Use **cgd_catalog** — join `JOIN cgd_catalog cg ON UPPER(TRIM(bl.inferred_section_code)) = UPPER(TRIM(cg.section_code))` and add `AND (cg.cgd_description ILIKE '%keyword%' OR cg.system_name ILIKE '%keyword%' OR cg.cgd_code ILIKE '%keyword%')` for words from the user question (transformer, kVA, feeder, cable, termination, etc.). Optionally **section_catalog** to resolve section name → **section_code** first in a CTE.

2. **BOQ lines:** Match **`bl.description OR bl.wbs_cgd_heading`** for the same keywords (use `(bl.description ILIKE '%%x%%' OR bl.wbs_cgd_heading ILIKE '%%x%%')`).

3. **1000 kVA transformer:** Use `(bl.description ILIKE '%%1000%%' OR bl.description ILIKE '%%1,000%%')` AND `(bl.description ILIKE '%%kva%%' OR bl.wbs_cgd_heading ILIKE '%%kva%%')` AND `(bl.description ILIKE '%%transform%%' OR bl.wbs_cgd_heading ILIKE '%%transform%%')` — still `is_priced_line`.

4. Return **unit_rate**, **unit**, **description**, **ref_code**, **wbs_cgd_heading**, **inferred_section_code**, and catalogue fields if joined. **LIMIT 80**.

Output ONLY the SQL."""

SQL_FIRST_RETRY_USER = """The database rejected this SQL:

{sql}

Error:
{err}

Write ONE corrected SELECT only (no markdown). Same rules as before."""

SQL_FIRST_ANSWER_SYSTEM = """You answer the user using ONLY the JSON in DB_RESULT_JSON (database query result).

Rules:
- Natural language, concise. Do not paste raw JSON.
- Every number, count, and amount must match the JSON exactly — no rounding, no guessing.
- If row_count is 0 or rows empty, say clearly that no matching rows were returned.
- If the question asked for a total/sum, state the value from the appropriate column in rows.
- If **several rows** were returned for a **rate** or **quantity** question, choose the **one row** whose description (or wbs_cgd_heading if present) best matches the user’s product phrase and report **that** row’s unit_rate or quantity; mention briefly if other similar lines exist.
- When **source_file**, **sheet_name**, and/or **excel_row** appear on a row, state them in the answer so the user can open the exact workbook location (e.g. “Source: <file>, sheet <sheet>, Excel row <excel_row>”)."""


def extract_one_select(raw: str) -> str:
    s = raw.strip()
    m = re.search(r"```(?:sql)?\s*([\s\S]*?)```", s, re.IGNORECASE)
    if m:
        s = m.group(1).strip()
    m2 = re.search(r"(?is)\bselect\b[\s\S]+", s)
    if m2:
        s = m2.group(0).strip()
    return s.rstrip(";").strip()


_EMPTY_DB_JSON = json.dumps({"columns": [], "row_count": 0, "rows": []}, ensure_ascii=False)


def run_sql_first_pipeline(
    user_message: str,
    *,
    settings: Settings | None = None,
    client: OpenAI | None = None,
) -> dict[str, Any]:
    """
    Generate SQL, execute (retry / broaden / keyword fallback), enrich BOQ sources.
    Does not run the final natural-language answer LLM.

    Return dict keys include: ok, error_kind, reply_hint, sql, cols, rows, exec_err,
    tool_trace, sql_source_rows, rows_for_llm, payload, prompt_tokens, completion_tokens.
    """
    settings = settings or get_settings()
    client = client or OpenAI(api_key=settings.openai_api_key)
    schema = get_query_schema_for_sql_first()
    trace: list[dict[str, Any]] = []

    def _call_llm(messages: list[dict[str, str]]) -> tuple[str, int, int]:
        r = client.chat.completions.create(
            model=settings.openai_chat_model,
            temperature=0,
            messages=messages,
        )
        ch = r.choices[0]
        text = (ch.message.content or "").strip()
        pt = int((r.usage.prompt_tokens if r.usage else 0) or 0)
        ct = int((r.usage.completion_tokens if r.usage else 0) or 0)
        return text, pt, ct

    qnorm = _normalize_question_for_sql(user_message)
    pt = ct = 0
    msg1, p1, c1 = _call_llm(
        [
            {"role": "system", "content": SQL_FIRST_SYSTEM + schema},
            {"role": "user", "content": qnorm},
        ]
    )
    pt += p1
    ct += c1
    sql = extract_one_select(msg1)
    if not sql:
        trace.append(
            {
                "tool": "sql_first_pipeline",
                "sql": "",
                "row_count": 0,
                "error": "model returned no SELECT",
            }
        )
        return {
            "ok": False,
            "error_kind": "no_sql",
            "reply_hint": (
                "Could not obtain a SQL query from the model. Try rephrasing or use agent mode "
                "(turn off CIDB_RAG_SQL_FIRST)."
            ),
            "sql": "",
            "cols": [],
            "rows": [],
            "exec_err": None,
            "tool_trace": trace,
            "sql_source_rows": [],
            "rows_for_llm": [],
            "payload": _EMPTY_DB_JSON,
            "prompt_tokens": pt,
            "completion_tokens": ct,
        }

    rows: list[dict[str, Any]] = []
    cols: list[str] = []
    err: str | None = None
    with get_conn() as conn:
        cols, rows, err = execute_readonly_query(conn, sql)

    if err:
        msg2, p2, c2 = _call_llm(
            [
                {"role": "system", "content": SQL_FIRST_SYSTEM + schema},
                {"role": "user", "content": qnorm},
                {"role": "assistant", "content": sql},
                {
                    "role": "user",
                    "content": SQL_FIRST_RETRY_USER.format(sql=sql[:4000], err=err),
                },
            ]
        )
        pt += p2
        ct += c2
        sql2 = extract_one_select(msg2)
        if sql2:
            sql = sql2
            with get_conn() as conn:
                cols, rows, err = execute_readonly_query(conn, sql)

    broadened = False
    if not err and len(rows) == 0:
        msg_b, p_b, c_b = _call_llm(
            [
                {"role": "system", "content": SQL_FIRST_SYSTEM + schema},
                {"role": "user", "content": qnorm},
                {"role": "assistant", "content": sql},
                {
                    "role": "user",
                    "content": SQL_FIRST_BROADEN_USER.format(
                        sql=sql[:4000],
                        question=qnorm,
                    ),
                },
            ]
        )
        pt += p_b
        ct += c_b
        sql_b = extract_one_select(msg_b)
        if sql_b:
            with get_conn() as conn:
                cols_b, rows_b, err_b = execute_readonly_query(conn, sql_b)
            if not err_b:
                sql, cols, rows, err = sql_b, cols_b, rows_b, err_b
                broadened = bool(rows)

    trace_notes: list[str] = []
    if broadened:
        trace_notes.append("broadened_after_empty")

    def _try_keyword_fallback(*, after_error: bool) -> None:
        nonlocal sql, cols, rows, err
        dim_sql = _dimension_led_fallback_sql(qnorm)
        if dim_sql:
            with get_conn() as conn:
                cols_d, rows_d, err_d = execute_readonly_query(conn, dim_sql)
            if not err_d and rows_d:
                sql, cols, rows, err = dim_sql, cols_d, rows_d, None
                trace_notes.append(
                    "dimension_led_fallback_after_sql_error" if after_error else "dimension_led_fallback"
                )
                return
        for priced_only in (True, False):
            for mode in ("and", "or"):
                fb_sql = _keyword_fallback_select_sql(
                    qnorm, mode=mode, priced_only=priced_only
                )
                if not fb_sql:
                    continue
                with get_conn() as conn:
                    cols_k, rows_k, err_k = execute_readonly_query(conn, fb_sql)
                if err_k or not rows_k:
                    continue
                sql, cols, rows, err = fb_sql, cols_k, rows_k, None
                tag = "keyword_token_fallback_after_sql_error" if after_error else "keyword_token_fallback"
                tag += f"_{mode}"
                if not priced_only:
                    tag += "_including_unpriced"
                trace_notes.append(tag)
                return
        return

    if not err and len(rows) == 0:
        _try_keyword_fallback(after_error=False)

    if err:
        _try_keyword_fallback(after_error=True)

    tr: dict[str, Any] = {
        "tool": "sql_first_pipeline",
        "sql": sql[:4000],
        "row_count": len(rows),
        "error": err,
    }
    if trace_notes:
        tr["note"] = ";".join(trace_notes)
    trace.append(tr)

    if err:
        return {
            "ok": False,
            "error_kind": "sql_exec",
            "reply_hint": f"The generated SQL could not be run: {err}",
            "sql": sql,
            "cols": cols,
            "rows": rows,
            "exec_err": err,
            "tool_trace": trace,
            "sql_source_rows": [],
            "rows_for_llm": [],
            "payload": _EMPTY_DB_JSON,
            "prompt_tokens": pt,
            "completion_tokens": ct,
        }

    sql_source_rows: list[dict[str, Any]] = []
    rows_for_llm: list[dict[str, Any]] = rows[:50]
    with get_conn() as conn:
        sql_source_rows, rows_for_llm = enrich_boq_sources(conn, cols, rows)
    payload = format_query_result(cols, rows_for_llm)

    return {
        "ok": True,
        "error_kind": None,
        "reply_hint": "",
        "sql": sql,
        "cols": cols,
        "rows": rows,
        "exec_err": None,
        "tool_trace": trace,
        "sql_source_rows": sql_source_rows,
        "rows_for_llm": rows_for_llm,
        "payload": payload,
        "prompt_tokens": pt,
        "completion_tokens": ct,
    }


def run_sql_first_chat(
    user_message: str,
    *,
    settings: Settings | None = None,
    client: OpenAI | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    client = client or OpenAI(api_key=settings.openai_api_key)
    pipe = run_sql_first_pipeline(user_message, settings=settings, client=client)
    pt = int(pipe["prompt_tokens"])
    ct = int(pipe["completion_tokens"])
    trace = pipe["tool_trace"]

    if not pipe["ok"]:
        return {
            "reply": str(pipe["reply_hint"]),
            "tool_trace": trace,
            "vector_chunks": [],
            "sql_source_rows": list(pipe.get("sql_source_rows") or []),
            "routing": compute_routing_from_trace(trace),
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": pt + ct,
            "embedding_prompt_tokens": 0,
            "embedding_total_tokens": 0,
        }

    r = client.chat.completions.create(
        model=settings.openai_chat_model,
        temperature=0,
        messages=[
            {"role": "system", "content": SQL_FIRST_ANSWER_SYSTEM},
            {
                "role": "user",
                "content": (
                    f"QUESTION:\n{user_message.strip()}\n\n"
                    f"DB_RESULT_JSON:\n{pipe['payload']}\n\n"
                    "Answer the question in plain language."
                ),
            },
        ],
    )
    ch = r.choices[0]
    ans = (ch.message.content or "").strip()
    su = r.usage
    p3 = int((su.prompt_tokens if su else 0) or 0)
    c3 = int((su.completion_tokens if su else 0) or 0)

    return {
        "reply": ans,
        "tool_trace": trace,
        "vector_chunks": [],
        "sql_source_rows": list(pipe.get("sql_source_rows") or []),
        "routing": compute_routing_from_trace(trace),
        "prompt_tokens": pt + p3,
        "completion_tokens": ct + c3,
        "total_tokens": pt + p3 + ct + c3,
        "embedding_prompt_tokens": 0,
        "embedding_total_tokens": 0,
    }
