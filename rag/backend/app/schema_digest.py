"""Schema hints for tools. Primary source: ``query_schema.md`` next to this file."""

from pathlib import Path

import re

DIGEST_VERSION = "cidb-2026-04-prodesign"
_QUERY_SCHEMA_PATH = Path(__file__).with_name("query_schema.md")

SCHEMA_TOPICS: dict[str, str] = {
    "all": """
Workflow: (1) **Section codes** (V11, R12, …) or “what is section X?” → tool **prodesign_catalog_lookup** (then SQL on boq_lines if needed).
(2) BOQ **description-based** totals / counts / lists → **boq_aggregate_on_description**.
(3) Else **run_readonly_sql** (get_database_schema if needed).
(4) **vector_search** when similarity helps.
(5) Final reply = natural language; numbers from tool JSON only.
- Aggregates / trusted numbers: from SQL rows or EXACT_NUMERIC_COLUMNS_FROM_DB; never guess from embeddings alone.
- "Similar to" / fuzzy wording: vector_search; figures from EXACT_… block. Try vector_search before "no data" if SQL text match fails — never invent rates.

Allowed tables/views: projects, systems, section_catalog, cgd_catalog, cgd_dictionary_rules,
source_documents, boq_lines, boq_items (view), v_boq_priced_lines (view),
project_system_costs, project_metrics, price_index, exchange_rates, boq_line_embeddings.

Key columns:
- projects: project_id, project_name, country, city, building_type, project_type, project_year,
  gfa_m2, site_area_m2, floor_count, storey_count, basement_count, currency
- systems: system_id, system_code, system_name, system_group, discipline
- section_catalog: discipline, section_code (e.g. V11), section_name, scope_intent — from Master workbook *New list of sections*.
- cgd_catalog: discipline, section_code, section_name, system_name, cgd_code, cgd_description, … — from *Plumbing / Mechanical / Electrical catalogue* sheets (same section_code may repeat per discipline).
- cgd_dictionary_rules: domain, cgd_code_raw, cgd_title, rule_type, content — from *CDG Dictionary* sheet.
- boq_lines / boq_items: boq_line_id, project_id, ref_code (Prodesign Ref), description, unit, quantity,
  unit_rate, **amount** (line extended total = qty × rate), is_priced_line, inferred_section_code,
  hierarchy_level, section_ref, location_ref, system_ref, cgd_ref, wbs_cgd_heading.
  **Ref hierarchy** (dot-separated segments; segment digits often 1–9): depth **2** = Section, **3** = Preambles, **4** = Location,
  **5** = System, **6** = CGD, **7+** = Measured item. Join **inferred_section_code** to **section_catalog.section_code** for official section title.
  For “total amount for [item text]” use **SUM(amount)** (not total_price / line_total — those columns do not exist).
- project_system_costs: project_id, system_id, raw_cost, normalized_cost, currency,
  cost_per_m2_gfa, cost_per_site_area, cost_per_floor
- boq_line_embeddings: boq_line_id, embedding (vector), model_name — join to boq_lines for text
- price_index: country, year, cost_index_name, index_value, base_year
- exchange_rates: currency_code, year, rate_to_base, base_currency

Example SQL:
- Total raw cost by system for one project:
  SELECT s.system_code, psc.raw_cost FROM project_system_costs psc
  JOIN systems s ON s.system_id = psc.system_id
  JOIN projects p ON p.project_id = psc.project_id
  WHERE p.project_name ILIKE '%office%'
  LIMIT 50;
- Specific BOQ line (e.g. 630 kVA transformer) — match **class + spec**; avoid mixing generators:
  SELECT bl.boq_line_id, bl.description, bl.unit_rate, bl.unit, p.project_name
  FROM boq_lines bl JOIN projects p ON p.project_id = bl.project_id
  WHERE bl.is_priced_line AND bl.description ILIKE '%630%' AND bl.description ILIKE '%kva%'
    AND bl.description ILIKE '%transformer%'
  LIMIT 20;
- **Total amount** for a named kit across all matching priced lines (e.g. RMU / Ring Main Unit) — **SQL only**, SUM(amount):
  SELECT COALESCE(SUM(bl.amount), 0) AS total_amount
  FROM boq_lines bl
  WHERE bl.is_priced_line
    AND (bl.description ILIKE '%rmu%' OR bl.description ILIKE '%ring main%');
- Section **V11** name + BOQ priced lines in that section (example pattern):
  SELECT sc.section_name, bl.boq_line_id, bl.ref_code, bl.description, bl.amount
  FROM boq_lines bl
  LEFT JOIN section_catalog sc ON UPPER(TRIM(sc.section_code)) = UPPER(TRIM(bl.inferred_section_code))
  WHERE bl.is_priced_line AND UPPER(TRIM(bl.inferred_section_code)) = 'V11'
  LIMIT 50;
""",
    "projects": "projects: filter by country, building_type, project_year, gfa_m2; join to boq_lines on project_id.",
    "boq": """boq_lines / boq_items: priced rows is_priced_line = true.
Columns: unit_rate (unit price), amount (line total), quantity, description.
"Total amount for X" → SELECT COALESCE(SUM(amount),0) ... WHERE is_priced_line AND description ILIKE patterns (try synonyms, e.g. RMU + ring main).""",
    "systems": "systems + project_system_costs: system-level rollups per project.",
    "costs": "project_system_costs, project_metrics, price_index, exchange_rates. For client-style benchmarks (per m² GFA, system % split, S10/R11/R12, escalation) follow query_schema.md section **client_benchmark_question_logic**.",
    "vectors": "boq_line_embeddings: vector column; use vector_search tool instead of raw <=> unless you know the literal vector.",
    "prodesign": """
Prodesign Master catalogue (Excel → Postgres via load_boq_to_pg.py --catalogue):
- **New list of sections** → table **section_catalog** (discipline, section_code, section_name, scope_intent).
- **Plumbing catalogue**, **Mechanical catalogue**, **Electrical catalogue** → **cgd_catalog** (section_code + systems + CGD rows per sheet/discipline).
- **CDG Dictionary** → **cgd_dictionary_rules** (rule lines per CGD code).

BoQ **Ref** column (stored as boq_lines.ref_code): each extra `.segment` is one level deeper. Typical mapping (2 segment root = section row):
  2 segments → Section | 3 → Preambles | 4 → Location | 5 → System | 6 → CGD | 7+ → Measured item.
Use **boq_lines.hierarchy_level** when populated (section|preambles|location|system|cgd|measured_item).

Resolve a code before explaining: tool **prodesign_catalog_lookup**("V11") or SQL JOIN section_catalog on inferred_section_code.
""",
}


def _extract_markdown_section(md: str, topic: str) -> str | None:
    key = topic.strip().lower()
    lines = md.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^##\s+(.+)$", line.strip())
        if not m:
            continue
        name = m.group(1).strip().lower()
        if name != key:
            continue
        start = i + 1
        end = len(lines)
        for j in range(start, len(lines)):
            if re.match(r"^##\s+", lines[j].strip()):
                end = j
                break
        sec = "\n".join(lines[start:end]).strip()
        return sec if sec else None
    return None


def get_query_schema_for_sql_first(*, max_chars: int = 28_000) -> str:
    """Full (truncated) single-file schema for text-to-SQL mode."""
    if _QUERY_SCHEMA_PATH.is_file():
        t = _QUERY_SCHEMA_PATH.read_text(encoding="utf-8")
        return t[:max_chars] if len(t) > max_chars else t
    return get_schema_digest("all")[:max_chars]


def get_schema_digest(topic: str = "all") -> str:
    key = (topic or "all").strip().lower()
    if _QUERY_SCHEMA_PATH.is_file():
        body = _QUERY_SCHEMA_PATH.read_text(encoding="utf-8")
        if key != "all":
            sec = _extract_markdown_section(body, key)
            if sec:
                return f"CIDB query schema (topic={key}, file=query_schema.md)\n\n{sec}"
        return f"CIDB query schema (topic=all, file=query_schema.md)\n\n{body}"
    body = SCHEMA_TOPICS.get(key) or SCHEMA_TOPICS["all"]
    return f"CIDB schema digest v{DIGEST_VERSION} (fallback, topic={key})\n{body.strip()}"
