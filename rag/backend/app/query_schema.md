# CIDB — single query schema (Postgres)

Use this file for **text-to-SQL**: one place for tables, columns, and patterns.  
Full DDL: repo `sql/02_schema.sql`. Allowed tables must match `app/sql_safe.py` allowlist.

---

## all

### Allowed tables / views

`projects`, `systems`, `section_catalog`, `cgd_catalog`, `cgd_dictionary_rules`,  
`source_documents`, `boq_lines`, `boq_items` (view), `v_boq_priced_lines` (view),  
`project_system_costs`, `project_metrics`, `price_index`, `exchange_rates`, `boq_line_embeddings`

### BOQ money columns (critical)

- **`amount`** — line extended total (what users mean by “total amount” for a line).  
- **`unit_rate`** — unit price.  
- **`quantity`** — qty.  
- There is **no** `total_price`, `line_total`, or `extended_cost` column — do not invent them.

### Priced lines

Filter **`boq_lines.is_priced_line = true`** when summing item costs or unit rates from BOQ.

### Prodesign `ref_code` depth (dot segments) — structural key

**Ref** is not a decorative label: it encodes **hierarchy level** and **parent–child** relationships. Count **segments** separated by `.` (often digits 1–9 per segment). *Typical* mapping (Prodesign stored BoQ / standard §2.6):

| Segments (depth) | Hierarchy level | Example `ref_code` |
|-----------------:|-----------------|--------------------|
| 2 | **Section** | `2.1` |
| 3 | **Preambles** | `2.1.1` |
| 4 | **Location** | `2.1.1.1` |
| 5 | **System** | `2.1.1.1.1` |
| 6 | **CGD** (component group descriptor) | `2.1.1.1.1.1` |
| 7+ | **Measured item** (commercial; priced lines usually here) | `2.1.1.1.1.1.1` |

**Parent chain (fixed order):** Section → contains Preambles and Locations → Location contains Systems → System contains CGDs → CGD contains Measured items. Each measured item belongs to **one** section, location, system, and CGD on its ancestor chain.

Use **`boq_lines.hierarchy_level`** when populated: `section`, `preambles`, `location`, `system`, `cgd`, `measured_item`. **Description** is row *content* at that level, not the primary signal for level (decode from **Ref** / stored hierarchy fields).

### Structural vs commercial (Prodesign standard)

- **Structural** hierarchy rows (section, preambles, location, system, cgd): carry context; **`is_priced_line`** is usually false. Columns **`is_structural_row`** / **`parent_ref`** / **`section_ref`** / **`location_ref`** / **`system_ref`** / **`cgd_ref`** / **`ref_depth`** (segment count of **`ref_code`**) support decoding and filters.
- **Commercial** rows: **measured items** — filter **`is_priced_line = true`** for **`SUM(amount)`**, **`AVG(unit_rate)`**, benchmarks, and rate retrieval unless the user explicitly wants preamble/heading text.
- **Do not** treat preambles or CGD headings as priced lines for cost totals.

### Prodesign Master catalogue R1 — index of the dataset (controlled vocabulary)

The workbook **`Prodesign Master catalogue R1.xlsx`** is the **master index** for how sections, systems, and **CGDs** are named and grouped. It is **not** the priced BoQ: project BoQs live in **`boq_lines`**. The catalogue tells you **which section codes and CGD families exist** so SQL can join and filter BoQ rows consistently.

**Sheets observed in the workbook** (load via `tools/load_boq_to_pg.py --catalogue`):

| Sheet | Role | Typical columns (→ Postgres) |
|-------|------|------------------------------|
| **New list of sections** | All disciplines’ **sections** | Discipline, Section code, Section name/title, Scope intent → **`section_catalog`** (`discipline`, `section_code`, `section_name`, `scope_intent`) |
| **Plumbing catalogue** | **Systems + CGDs** under plumbing sections | Section Code, Section Name, System name, CGD code, CGD description, Applicability intent, Functional order, Explanatory note → **`cgd_catalog`** |
| **Mechanical catalogue** | Same pattern, mechanical | → **`cgd_catalog`** (`discipline` = Mechanical) |
| **Electrical catalogue** | Same pattern, electrical (rows may start after header rows) | → **`cgd_catalog`** |
| **CDG Dictionary** | Rules per CGD (definition, applies to, …) | CGD Code, CGD Title, Rule Type, Content → **`cgd_dictionary_rules`** |
| **Sheet1** | Often empty / scratch | Ignore for queries unless populated |

**Six levels in the BoQ** (standard §2.5): **Section** → **Preambles** → **Location** → **System** → **Component Group Descriptor (CGD)** → **Measured item**. The first five are **structural**; only **measured items** are the primary **price-bearing** records (`unit`, `quantity`, `unit_rate`, `amount`). The catalogue sheets describe **section + system + CGD** vocabulary; **preambles, locations, and measured lines** come from each project’s BoQ **`ref_code`** / row sequence.

### Prodesign Master catalogue R1 → Postgres (do this in SQL)

It is **not** queried as a file inside SQL; you use these tables:

| Workbook sheet | Table |
|----------------|--------|
| New list of sections | **section_catalog** |
| Plumbing / Mechanical / Electrical catalogue | **cgd_catalog** |
| CDG Dictionary | **cgd_dictionary_rules** |

**Workflow (one `SELECT`, usually with `WITH`):**

1. **Find the code** — From **section_catalog**, match `section_name` or `section_code` (e.g. V11 = “High-voltage power supply…”).  
   From **cgd_catalog**, match `section_code`, `system_name`, `cgd_code`, or `cgd_description` for component-level rows.  
2. **Search the whole BOQ** — Use that **section_code** on **boq_lines** via **`inferred_section_code`** (join with `UPPER(TRIM(...))`).  
   Add **description** / **ref_code** / **inferred_cgd_code** / **wbs_cgd_heading** filters if the question is about a specific item.

**Example — section name → code → all priced lines in that section:**

```sql
WITH sec AS (
  SELECT DISTINCT section_code, section_name, discipline
  FROM section_catalog
  WHERE section_name ILIKE '%high%voltage%'
     OR UPPER(TRIM(section_code)) = 'V11'
)
SELECT bl.boq_line_id, bl.ref_code, bl.description, bl.unit, bl.quantity, bl.unit_rate, bl.amount,
       s.section_code, s.section_name, p.project_name
FROM boq_lines bl
JOIN sec s ON UPPER(TRIM(bl.inferred_section_code)) = UPPER(TRIM(s.section_code))
JOIN projects p ON p.project_id = bl.project_id
WHERE bl.is_priced_line
LIMIT 100
```

**Example — CGD row in catalogue, then BOQ lines in that section (narrow with text if needed):**

```sql
WITH cg AS (
  SELECT DISTINCT section_code, cgd_code, cgd_description
  FROM cgd_catalog
  WHERE section_code IS NOT NULL
    AND (cgd_description ILIKE '%ring main%' OR cgd_code ILIKE '%RMU%')
)
SELECT bl.boq_line_id, bl.description, bl.amount, bl.inferred_section_code, cg.cgd_code
FROM boq_lines bl
JOIN cg ON UPPER(TRIM(bl.inferred_section_code)) = UPPER(TRIM(cg.section_code))
WHERE bl.is_priced_line
  AND (bl.description ILIKE '%rmu%' OR bl.wbs_cgd_heading ILIKE '%rmu%')
LIMIT 100
```

**Rate / transformer kVA — always check `wbs_cgd_heading` as well as `description`:**

```sql
SELECT bl.unit_rate, bl.unit, bl.description, bl.wbs_cgd_heading, bl.ref_code, bl.inferred_section_code
FROM boq_lines bl
WHERE bl.is_priced_line
  AND (bl.description ILIKE '%1000%' OR bl.description ILIKE '%1,000%' OR bl.wbs_cgd_heading ILIKE '%1000%')
  AND (bl.description ILIKE '%kva%' OR bl.wbs_cgd_heading ILIKE '%kva%')
  AND (bl.description ILIKE '%transform%' OR bl.wbs_cgd_heading ILIKE '%transform%')
LIMIT 80
```

**Feeder / cable / termination** — match words across **description** and **wbs_cgd_heading**:

```sql
SELECT bl.unit_rate, bl.unit, bl.description, bl.wbs_cgd_heading, bl.ref_code
FROM boq_lines bl
WHERE bl.is_priced_line
  AND (
    (bl.description ILIKE '%feeder%' OR bl.wbs_cgd_heading ILIKE '%feeder%')
    OR (bl.description ILIKE '%cable%' OR bl.wbs_cgd_heading ILIKE '%cable%')
  )
  AND (bl.description ILIKE '%termin%' OR bl.wbs_cgd_heading ILIKE '%termin%')
LIMIT 80
```

### Key columns (short)

- **projects**: `project_id`, `project_name`, `country`, `building_type`, `project_year`, `gfa_m2`, `currency`, …  
- **boq_lines**: `boq_line_id`, `project_id`, `source_document_id`, **`sheet_name`**, **`excel_row`** (original Excel row number), `ref_code`, `description`, `unit`, `quantity`, `unit_rate`, `amount`, `is_priced_line`, `inferred_section_code`, `hierarchy_level`, `section_ref`, `location_ref`, `system_ref`, `cgd_ref`, …  
- **source_documents**: `file_name` (workbook filename), `project_id` — **join from boq_lines** to show where a line came from: `JOIN source_documents sd ON sd.source_document_id = bl.source_document_id` then select `sd.file_name`, `bl.sheet_name`, `bl.excel_row`.  
- **section_catalog**: `discipline`, `section_code`, `section_name`, `scope_intent`  
- **cgd_catalog**: `discipline`, `section_code`, `section_name`, `system_name`, `cgd_code`, `cgd_description`, …  
- **project_system_costs**: `project_id`, `system_id`, `raw_cost`, `normalized_cost`, `cost_per_m2_gfa`, …

### Example SELECT patterns

**Total amount for text in description (synonyms OR):**

```sql
SELECT COALESCE(SUM(bl.amount), 0) AS total_amount
FROM boq_lines bl
WHERE bl.is_priced_line
  AND (bl.description ILIKE '%rmu%' OR bl.description ILIKE '%ring main%')
```

**Specific kit — require several words (AND, never OR between rating and class):**

```sql
SELECT bl.boq_line_id, bl.description, bl.unit_rate, bl.amount, bl.unit
FROM boq_lines bl
WHERE bl.is_priced_line
  AND bl.description ILIKE '%630%'
  AND bl.description ILIKE '%kva%'
  AND bl.description ILIKE '%transformer%'
LIMIT 50
```

**Total amount for one rated transformer (example 500 kVA)** — all conditions AND:

```sql
SELECT COALESCE(SUM(bl.amount), 0) AS total_amount
FROM boq_lines bl
WHERE bl.is_priced_line
  AND bl.description ILIKE '%500%'
  AND bl.description ILIKE '%kva%'
  AND bl.description ILIKE '%transformer%'
```

**Unit for named item (e.g. insulating mats):**

```sql
SELECT bl.unit, bl.description, bl.ref_code
FROM boq_lines bl
WHERE bl.is_priced_line
  AND bl.description ILIKE '%insulat%'
  AND bl.description ILIKE '%mat%'
LIMIT 30
```

**Rate for named equipment (e.g. bus coupler) — list lines, do not sum unrelated items:**

```sql
SELECT bl.unit_rate, bl.amount, bl.unit, bl.description, bl.ref_code
FROM boq_lines bl
WHERE bl.is_priced_line
  AND bl.description ILIKE '%bus%'
  AND bl.description ILIKE '%coupler%'
LIMIT 25
```

**Section code V11 + catalogue title:**

```sql
SELECT sc.section_name, bl.boq_line_id, bl.ref_code, bl.description, bl.amount
FROM boq_lines bl
LEFT JOIN section_catalog sc
  ON UPPER(TRIM(sc.section_code)) = UPPER(TRIM(bl.inferred_section_code))
WHERE bl.is_priced_line
  AND UPPER(TRIM(bl.inferred_section_code)) = 'V11'
LIMIT 50
```

**Project + BOQ join:**

```sql
SELECT p.project_name, bl.description, bl.amount
FROM boq_lines bl
JOIN projects p ON p.project_id = bl.project_id
WHERE bl.is_priced_line
LIMIT 50
```

**Count lines matching text:**

```sql
SELECT COUNT(*) AS n
FROM boq_lines bl
WHERE bl.is_priced_line AND bl.description ILIKE '%fire extinguisher%'
```

---

## prodesign

**Master catalogue = index; BoQ = instance data.**  
Load: `tools/load_boq_to_pg.py --catalogue`.

- **New list of sections** → **`section_catalog`** (discipline, section codes R11, U39, V11, …, names, scope).  
- **Plumbing / Mechanical / Electrical catalogue** → **`cgd_catalog`** (per section: **system_name**, **cgd_code**, **cgd_description**, **functional_order**, applicability, explanatory note).  
- **CDG Dictionary** → **`cgd_dictionary_rules`**.

**Query pattern:** resolve **section_code** / **system** / **CGD** text in **`section_catalog`** / **`cgd_catalog`**, then **`JOIN boq_lines`** on **`UPPER(TRIM(inferred_section_code))`** (and narrow by **`description`** / **`wbs_cgd_heading`** / **`ref_code`** depth for measured items).  
**Hierarchy level** on a BoQ row follows **Ref segment depth** (see table at top of this file); catalogue rows do not replace Ref decoding.

Resolve codes with SQL or **`prodesign_catalog_lookup`**.

---

## boq

- **Totals / sums / averages**: always **`WHERE bl.is_priced_line`** (measured items) unless explicitly listing structural rows.  
- **Rates / qty**: **`unit_rate`**, **`quantity`**, **`amount`** on **`boq_lines`**.  
- **Hierarchy-aware filters**: **`hierarchy_level`**, **`ref_depth`**, **`parent_ref`**, **`section_ref`**, **`location_ref`**, **`system_ref`**, **`cgd_ref`**, **`decode_status`**.  
- **Phase 2 tagging** (when populated): **`component_category_id`**, **`material_id`**, **`installation_location_id`**, **`floor_type_id`**, **`size_dn_mm`**, **`fixture_type`**, **`equipment_type`**.  
- **List / explain**: join **`source_documents`** for **`file_name`**, **`bl.sheet_name`**, **`bl.excel_row`**.  
- View **`boq_items`** = priced lines only (canonical “item” shape); base table is **`boq_lines`**.

---

## cidb_phases (question → data)

**Phase 1 — SQL + project metadata (core)**  
- *Cost per m², by country/year/building type, system totals*: **`projects`**, **`project_system_costs`**, **`systems`**, **`price_index`**, **`exchange_rates`**.  
- *Line rates, descriptions, quantities*: **`boq_lines`** + **`projects`** + **`source_documents`**.  
- *Section/CGD meaning*: **`section_catalog`**, **`cgd_catalog`**, **`cgd_dictionary_rules`** then join BOQ on **`inferred_section_code`**.

**Phase 2 — structured tagging**  
- *Component / material / install location / floor type*: filter **`boq_lines`** on FKs to **`component_categories`**, **`materials`**, **`installation_locations`**, **`floor_types`** when those columns are set.  
- *Project KPIs*: **`project_metrics`** (refresh from loader/refresh functions when used).

**Phase 3 — advanced**  
- *Semantic similarity*: **`boq_line_embeddings`** + app retrieval (hybrid with SQL).  
- *Normalization*: **`unit_rate_normalized`**, **`total_cost_normalized`**, **`price_base_year`** on lines when filled.

**Retrieval principle**: hierarchy + metadata filters **first**, description/CGD text next; vector similarity **inside** the candidate set, not as sole source for aggregates.

---

## client_benchmark_question_logic

Structured guidance for **client-style benchmark / estimating** questions. **Use SQL on these tables; do not answer benchmarks from vector similarity alone.**

### Core rules

1. **Filter `projects` first** when the user names **country**, **building_type**, **project_year**, **GFA** (`gfa_m2`), **site area** (`site_area_m2`), **floors** (`floor_count`, `storey_count`), **basement** (`basement_count`). Use `WHERE` + `AND`; do not invent filters.
2. **System-level costs** → **`project_system_costs`** JOIN **`systems`** ON `system_id`. Match **plumbing / drainage / fire / sprinkler** by **`systems.system_code`** (e.g. S10 cold water, R11 above-ground drainage, R12 below-ground, S63 sprinklers — codes must exist in loaded data) or **`system_name`** / **`system_group`** with `ILIKE` if codes unknown.
3. **“Per m² GFA”** → divide aggregated cost by **`projects.gfa_m2`** using `NULLIF(p.gfa_m2, 0)` to avoid divide-by-zero.
4. **“Per m² site area”** → divide by **`NULLIF(p.site_area_m2, 0)`**.
5. **“Per floor”** → divide by **`NULLIF(p.floor_count, 0)`** or **`storey_count`** per question wording; state which you used.
6. **“Over X storeys”** → `p.storey_count > X` or `p.floor_count > X` (match column to data).
7. **“Adjusted to current-year prices” / escalation** → JOIN **`price_index`** on **country** + **year** (and `cost_index_name` if user names one). Apply an explicit ratio, e.g. `cost * (idx_target.index_value / NULLIF(idx_project.index_value, 0))` with two `price_index` aliases (project year vs target year). If **`price_index`** has no rows, return what exists and state that escalation data is missing.
8. **Multi-currency** → **`exchange_rates`** when comparing projects in different **`projects.currency`**.
9. **Precomputed KPIs** → **`project_metrics`** when populated (`cost_per_m2_gfa`, `pipe_length_per_m2`, etc.); else compute from **`boq_lines`** + **`projects`**.

### Question pattern → implementation (summary)

| User intent (examples) | Primary tables | SQL shape |
|------------------------|----------------|-----------|
| Typical plumbing cost per m² GFA, office, Mauritius, escalated | `projects`, `project_system_costs`, `systems`, `price_index` | Filter projects; sum plumbing-related `raw_cost` or `normalized_cost` per project; divide by `gfa_m2`; average across projects; optional index join |
| Sprinkler cost per m², offices over X storeys | same + `storey_count` | Filter `systems` (e.g. S63 / sprinkler); same cost ÷ GFA |
| Above-ground drainage per floor by floor type | `project_system_costs`, `systems`, `projects`, (Phase 2) `floor_types` / tagged `boq_lines` | R11 system total ÷ floor count; add floor-type breakdown only if data tagged |
| Cold water total for 10,000 m² office (parametric) | `project_metrics` or aggregated benchmark | `AVG(cost_per_m2_gfa)` × 10000 or similar; label as **indicative** |
| % split: water supply vs drainage vs fire vs irrigation | `project_system_costs`, `systems` | `SUM` by `system_group` / code; window `SUM() OVER ()` for % of plumbing total |
| Total S10 in Mauritius offices, escalated | `projects`, `project_system_costs`, `systems`, `price_index` | `system_code = 'S10'` (if stored); filter country, building_type |
| R11 vs R12 comparison | `project_system_costs`, `systems` | Two aggregates or `CASE WHEN system_code IN (...)` |
| Pumping / equipment averages | `boq_lines`, `component_categories`, `equipment_type` | Filter priced lines + category/equipment; `AVG(unit_rate)`, `SUM(amount)` |
| Below-ground drainage per m² site area | `projects`, `project_system_costs` | R12 total ÷ `site_area_m2` |
| % pipework vs valves vs equipment (S10) | `boq_lines`, `component_categories` | `SUM(amount)` `GROUP BY` category label (needs **Phase 2** tagging) |
| DN50 uPVC average rate, escalated | `boq_lines`, `materials`, `projects`, `price_index` | `size_dn_mm`, `material_id`, `is_priced_line`; `AVG(unit_rate)`; join index by project year |
| Riser vs ceiling pipework rate diff | `boq_lines`, `installation_locations` | Same material+DN; `GROUP BY` location code (needs tagging) |
| Metres pipe per m² GFA | `boq_lines`, `projects` | `SUM(quantity)` where unit ≈ m ÷ `gfa_m2` |
| Valves per floor | `boq_lines`, `projects` | Count or sum valve lines ÷ `floor_count` |
| Sprinkler heads per m² | `boq_lines`, `projects` | Sum head qty ÷ `gfa_m2` |
| Rate trend over 5 years | `boq_lines`, `projects` | `GROUP BY p.project_year`, `AVG(unit_rate)` |
| Min / median / avg / upper quartile for item family | `boq_lines` | `PERCENTILE_CONT(0.5) WITHIN GROUP`, `MIN`, `AVG`, `PERCENTILE_CONT(0.75)` on filtered lines |
| Top cost drivers in one project | `boq_lines` | `ORDER BY amount DESC` priced lines; `%` of project total |
| Benchmark range / outlier vs portfolio | aggregated subquery | compare one project’s line `unit_rate` to portfolio stats (advanced) |

### Phase honesty

- **Phase 1** questions work when **`project_system_costs`** is populated (refresh from BOQ) and **`projects`** metadata is filled.
- **Phase 2** breakdowns (component %, DN, material, install location) need **`component_category_id`**, **`material_id`**, **`installation_location_id`**, **`size_dn_mm`**, etc. on **`boq_lines`**. If NULL, say tagging is not available and offer system-level or text-`ILIKE` fallback only with caveats.
- **Phase 3** (regression, forecast, anomaly z-scores, “missing items vs template”) is **not** implemented as automatic SQL — say so and return what **historical aggregates** can support.

### Vector search

Use **`boq_line_embeddings`** / hybrid **only** for **wording**, **similar line discovery**, or **explaining** a specific description — **not** for portfolio averages, % splits, or escalated benchmarks unless SQL has already narrowed `project_id` / `boq_line_id`.

---

## projects

Filter `projects` by `country`, `building_type`, `project_year`; join `boq_lines` on `project_id`.

---

## systems

`systems` + `project_system_costs` for system rollups per project.

---

## costs

`project_system_costs`, `project_metrics`, `price_index`, `exchange_rates`

---

## vectors

`boq_line_embeddings` — prefer the `vector_search` tool in agent mode, not raw `<=>` in ad-hoc SQL unless you must.
