-- Views and refresh helpers (Prodesign-aligned aggregates + project KPIs)

CREATE OR REPLACE VIEW v_boq_priced_lines AS
SELECT
    bl.*,
    p.project_name,
    sd.file_name,
    sd.discipline AS source_discipline
FROM boq_lines bl
JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
JOIN projects p ON p.project_id = bl.project_id
WHERE bl.is_priced_line;

-- Canonical naming per architecture doc (boq_items)
CREATE OR REPLACE VIEW boq_items AS
SELECT
    bl.boq_line_id AS boq_item_id,
    bl.project_id,
    bl.source_document_id,
    bl.sheet_name,
    bl.excel_row AS source_row_number,
    bl.ref_code,
    bl.description AS item_description_raw,
    bl.item_description_normalized,
    bl.inferred_system_id AS system_id,
    bl.component_category_id,
    bl.material_id,
    bl.installation_location_id,
    bl.floor_type_id,
    bl.size_dn_mm,
    bl.unit,
    bl.quantity,
    COALESCE(bl.unit_rate_raw, bl.unit_rate) AS unit_rate_raw,
    COALESCE(bl.total_cost_raw, bl.amount) AS total_cost_raw,
    bl.unit_rate_normalized,
    bl.total_cost_normalized,
    bl.price_base_year,
    bl.level_kind AS level_type,
    bl.fixture_type,
    bl.equipment_type,
    bl.tag_confidence,
    bl.is_priced_line,
    bl.inferred_section_code,
    bl.wbs_cgd_heading,
    bl.inferred_cgd_code
FROM boq_lines bl
WHERE bl.is_priced_line;

COMMENT ON VIEW boq_items IS 'Priced BOQ lines only; aligns with CIDB boq_items column intent.';

-- System totals + intensity metrics (Phase 1)
CREATE OR REPLACE FUNCTION cidb_refresh_project_system_costs()
RETURNS void
LANGUAGE sql
AS $$
    DELETE FROM project_system_costs;
    INSERT INTO project_system_costs (
        project_id, system_id, raw_cost, currency,
        cost_per_m2_gfa, cost_per_site_area, cost_per_floor
    )
    SELECT
        p.project_id,
        bl.inferred_system_id,
        SUM(bl.amount),
        MAX(p.currency),
        CASE WHEN MAX(p.gfa_m2) IS NOT NULL AND MAX(p.gfa_m2) > 0
            THEN SUM(bl.amount) / MAX(p.gfa_m2) END,
        CASE WHEN MAX(p.site_area_m2) IS NOT NULL AND MAX(p.site_area_m2) > 0
            THEN SUM(bl.amount) / MAX(p.site_area_m2) END,
        CASE WHEN MAX(p.floor_count) IS NOT NULL AND MAX(p.floor_count) > 0
            THEN SUM(bl.amount) / MAX(p.floor_count::numeric) END
    FROM boq_lines bl
    JOIN projects p ON p.project_id = bl.project_id
    WHERE bl.is_priced_line
      AND bl.inferred_system_id IS NOT NULL
    GROUP BY p.project_id, bl.inferred_system_id;
$$;

-- Project-level rollups (Phase 1–2)
CREATE OR REPLACE FUNCTION cidb_refresh_project_metrics()
RETURNS void
LANGUAGE sql
AS $$
    DELETE FROM project_metrics;
    INSERT INTO project_metrics (
        project_id,
        total_discipline_cost,
        total_plumbing_cost,
        cost_per_m2_gfa,
        cost_per_floor,
        pipe_length_per_m2,
        valves_per_floor,
        sprinkler_heads_per_m2,
        updated_at
    )
    SELECT
        p.project_id,
        COALESCE((
            SELECT SUM(bl.amount)
            FROM boq_lines bl
            WHERE bl.project_id = p.project_id AND bl.is_priced_line
        ), 0),
        COALESCE((
            SELECT SUM(bl.amount)
            FROM boq_lines bl
            JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
            WHERE bl.project_id = p.project_id
              AND bl.is_priced_line
              AND sd.discipline = 'Plumbing'
        ), 0),
        CASE WHEN p.gfa_m2 IS NOT NULL AND p.gfa_m2 > 0 THEN (
            SELECT SUM(bl.amount) / p.gfa_m2
            FROM boq_lines bl
            WHERE bl.project_id = p.project_id AND bl.is_priced_line
        ) END,
        CASE WHEN p.floor_count IS NOT NULL AND p.floor_count > 0 THEN (
            SELECT SUM(bl.amount) / p.floor_count::numeric
            FROM boq_lines bl
            WHERE bl.project_id = p.project_id AND bl.is_priced_line
        ) END,
        CASE WHEN p.gfa_m2 IS NOT NULL AND p.gfa_m2 > 0 THEN (
            SELECT SUM(bl.quantity) / p.gfa_m2
            FROM boq_lines bl
            WHERE bl.project_id = p.project_id
              AND bl.is_priced_line
              AND bl.unit IS NOT NULL
              AND LOWER(bl.unit) IN ('m', 'lm', 'metre', 'meter', 'm.')
        ) END,
        CASE WHEN p.floor_count IS NOT NULL AND p.floor_count > 0 THEN (
            SELECT SUM(bl.quantity) / p.floor_count::numeric
            FROM boq_lines bl
            JOIN component_categories cc ON cc.component_category_id = bl.component_category_id
            WHERE bl.project_id = p.project_id
              AND bl.is_priced_line
              AND cc.code = 'valves'
        ) END,
        CASE WHEN p.gfa_m2 IS NOT NULL AND p.gfa_m2 > 0 THEN (
            SELECT SUM(bl.quantity) / p.gfa_m2
            FROM boq_lines bl
            WHERE bl.project_id = p.project_id
              AND bl.is_priced_line
              AND (
                  bl.description ILIKE '%sprinkler%head%'
                  OR bl.equipment_type ILIKE '%sprinkler%'
              )
        ) END,
        now()
    FROM projects p;
$$;
