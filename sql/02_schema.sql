-- CIDB schema aligned with Prodesign Master catalogue + phased architecture.
-- Run after 01_extensions.sql. Adjust vector(...) dimension before embedding inserts.

-- ---------- Prodesign: section list (all disciplines) ----------
CREATE TABLE IF NOT EXISTS section_catalog (
    section_catalog_id BIGSERIAL PRIMARY KEY,
    discipline            TEXT NOT NULL,
    section_code          TEXT NOT NULL,
    section_name          TEXT,
    scope_intent          TEXT,
    UNIQUE (discipline, section_code)
);

-- Unified CGD rows from Prodesign sheets: Plumbing / Mechanical / Electrical catalogue
CREATE TABLE IF NOT EXISTS cgd_catalog (
    cgd_catalog_id       BIGSERIAL PRIMARY KEY,
    discipline           TEXT NOT NULL,
    section_code         TEXT NOT NULL,
    section_name         TEXT,
    system_name          TEXT NOT NULL,
    cgd_code             TEXT,
    cgd_description      TEXT,
    applicability_intent TEXT,
    functional_order     INTEGER,
    explanatory_note     TEXT
);

CREATE INDEX IF NOT EXISTS idx_cgd_catalog_section ON cgd_catalog (discipline, section_code);
CREATE INDEX IF NOT EXISTS idx_cgd_catalog_system ON cgd_catalog (section_code, system_name);

-- CDG Dictionary sheet: rules per CGD (Definition, Applies to, Must include, ...)
CREATE TABLE IF NOT EXISTS cgd_dictionary_rules (
    cgd_dictionary_id BIGSERIAL PRIMARY KEY,
    domain            TEXT NOT NULL DEFAULT 'Plumbing',
    cgd_code_raw      TEXT NOT NULL,
    cgd_title         TEXT NOT NULL,
    rule_type         TEXT NOT NULL,
    content           TEXT
);

CREATE INDEX IF NOT EXISTS idx_cgd_dict_code ON cgd_dictionary_rules (domain, cgd_code_raw);

-- ---------- Systems master (synced from section_catalog; names from Prodesign) ----------
CREATE TABLE IF NOT EXISTS systems (
    system_id     BIGSERIAL PRIMARY KEY,
    system_code   TEXT NOT NULL UNIQUE,
    system_name   TEXT,
    system_group  TEXT,
    parent_group  TEXT,
    discipline    TEXT
);

-- ---------- Phase 2: taxonomy masters (for tagging / breakdown queries) ----------
CREATE TABLE IF NOT EXISTS component_categories (
    component_category_id SMALLSERIAL PRIMARY KEY,
    code                  TEXT NOT NULL UNIQUE,
    label                 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS materials (
    material_id SMALLSERIAL PRIMARY KEY,
    code        TEXT NOT NULL UNIQUE,
    label       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS installation_locations (
    installation_location_id SMALLSERIAL PRIMARY KEY,
    code                     TEXT NOT NULL UNIQUE,
    label                    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS floor_types (
    floor_type_id SMALLSERIAL PRIMARY KEY,
    code          TEXT NOT NULL UNIQUE,
    label         TEXT NOT NULL
);

-- Seed canonical values (idempotent)
INSERT INTO component_categories (code, label) VALUES
    ('pipework', 'Pipework'),
    ('valves', 'Valves'),
    ('fittings', 'Fittings'),
    ('equipment', 'Equipment'),
    ('ancillaries', 'Ancillaries'),
    ('controls', 'Controls'),
    ('terminal_devices', 'Terminal devices'),
    ('testing_and_commissioning', 'Testing and commissioning')
ON CONFLICT (code) DO NOTHING;

INSERT INTO materials (code, label) VALUES
    ('upvc', 'uPVC'),
    ('hdpe', 'HDPE'),
    ('copper', 'Copper'),
    ('gi', 'GI'),
    ('stainless_steel', 'Stainless steel'),
    ('galvanised_steel', 'Galvanised steel'),
    ('c_pvc', 'c-PVC'),
    ('pvc', 'PVC')
ON CONFLICT (code) DO NOTHING;

INSERT INTO installation_locations (code, label) VALUES
    ('riser', 'Riser'),
    ('ceiling', 'Ceiling'),
    ('basement', 'Basement'),
    ('upper_floor', 'Upper floor'),
    ('service_duct', 'Service duct'),
    ('ceiling_void', 'Ceiling void'),
    ('external', 'External'),
    ('plant_room', 'Plant room'),
    ('double_wall', 'Double wall / boxing'),
    ('toilet_block', 'Toilet block')
ON CONFLICT (code) DO NOTHING;

INSERT INTO floor_types (code, label) VALUES
    ('typical', 'Typical'),
    ('basement', 'Basement'),
    ('podium', 'Podium'),
    ('roof', 'Roof'),
    ('plant_floor', 'Plant floor'),
    ('upper_floor', 'Upper floor')
ON CONFLICT (code) DO NOTHING;

-- ---------- Projects & document sources ----------
CREATE TABLE IF NOT EXISTS projects (
    project_id     BIGSERIAL PRIMARY KEY,
    project_name   TEXT NOT NULL,
    country        TEXT,
    city           TEXT,
    building_type  TEXT,
    project_type   TEXT,
    project_year   INTEGER,
    gfa_m2         NUMERIC(18, 4),
    site_area_m2   NUMERIC(18, 4),
    floor_count    INTEGER,
    storey_count   INTEGER,
    basement_count INTEGER,
    currency       TEXT DEFAULT 'MUR',
    notes          TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS source_documents (
    source_document_id BIGSERIAL PRIMARY KEY,
    project_id         BIGINT NOT NULL REFERENCES projects (project_id) ON DELETE CASCADE,
    file_name          TEXT NOT NULL,
    discipline         TEXT,
    sheet_name         TEXT,
    file_sha256        TEXT,
    imported_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, file_name)
);

-- ---------- BOQ: one row per Excel row; priced lines support Phase 2/3 columns ----------
CREATE TABLE IF NOT EXISTS boq_lines (
    boq_line_id               BIGSERIAL PRIMARY KEY,
    project_id                BIGINT NOT NULL REFERENCES projects (project_id) ON DELETE CASCADE,
    source_document_id        BIGINT NOT NULL REFERENCES source_documents (source_document_id) ON DELETE CASCADE,
    sheet_name                TEXT NOT NULL,
    excel_row                 INTEGER NOT NULL,
    ref_code                  TEXT,
    description               TEXT,
    unit                      TEXT,
    quantity                  NUMERIC(24, 6),
    unit_rate                 NUMERIC(24, 6),
    amount                    NUMERIC(24, 6),
    level_kind                TEXT,
    is_priced_line            BOOLEAN NOT NULL DEFAULT false,
    inferred_section_code     TEXT,
    inferred_system_id        BIGINT REFERENCES systems (system_id),
    wbs_depth                 INTEGER,
    wbs_cgd_heading           TEXT,
    inferred_cgd_code         TEXT,
    source_file_row_hash      TEXT,
    -- Aliases / Phase 2–3 (filled by ETL or parsers; nullable)
    item_description_normalized TEXT,
    component_category_id       INTEGER REFERENCES component_categories (component_category_id),
    material_id                 INTEGER REFERENCES materials (material_id),
    installation_location_id    INTEGER REFERENCES installation_locations (installation_location_id),
    floor_type_id               INTEGER REFERENCES floor_types (floor_type_id),
    size_dn_mm                  INTEGER,
    fixture_type                TEXT,
    equipment_type              TEXT,
    unit_rate_raw               NUMERIC(24, 6),
    total_cost_raw              NUMERIC(24, 6),
    unit_rate_normalized        NUMERIC(24, 6),
    total_cost_normalized       NUMERIC(24, 6),
    price_base_year             INTEGER,
    tag_confidence              NUMERIC(6, 4),
    UNIQUE (source_document_id, sheet_name, excel_row)
);

CREATE INDEX IF NOT EXISTS idx_boq_lines_project ON boq_lines (project_id);
CREATE INDEX IF NOT EXISTS idx_boq_lines_doc ON boq_lines (source_document_id);
CREATE INDEX IF NOT EXISTS idx_boq_lines_priced ON boq_lines (project_id) WHERE is_priced_line;
CREATE INDEX IF NOT EXISTS idx_boq_lines_section ON boq_lines (inferred_section_code);
CREATE INDEX IF NOT EXISTS idx_boq_lines_component ON boq_lines (component_category_id);

-- ---------- pgvector: semantic retrieval over item text ----------
CREATE TABLE IF NOT EXISTS boq_line_embeddings (
    boq_line_id BIGINT PRIMARY KEY REFERENCES boq_lines (boq_line_id) ON DELETE CASCADE,
    embedding   vector(1536) NOT NULL,
    model_name  TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS boq_line_embeddings_hnsw
    ON boq_line_embeddings
    USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS price_index (
    index_id         BIGSERIAL PRIMARY KEY,
    country          TEXT NOT NULL,
    year             INTEGER NOT NULL,
    cost_index_name  TEXT NOT NULL,
    index_value      NUMERIC(18, 6) NOT NULL,
    base_year        INTEGER NOT NULL,
    UNIQUE (country, year, cost_index_name)
);

CREATE TABLE IF NOT EXISTS exchange_rates (
    exchange_rate_id BIGSERIAL PRIMARY KEY,
    currency_code    TEXT NOT NULL,
    year             INTEGER NOT NULL,
    rate_to_base     NUMERIC(18, 8) NOT NULL,
    base_currency    TEXT NOT NULL DEFAULT 'USD',
    UNIQUE (currency_code, year, base_currency)
);

CREATE TABLE IF NOT EXISTS project_system_costs (
    project_system_cost_id BIGSERIAL PRIMARY KEY,
    project_id             BIGINT NOT NULL REFERENCES projects (project_id) ON DELETE CASCADE,
    system_id              BIGINT NOT NULL REFERENCES systems (system_id) ON DELETE RESTRICT,
    raw_cost               NUMERIC(24, 6) NOT NULL,
    normalized_cost        NUMERIC(24, 6),
    price_base_year        INTEGER,
    currency               TEXT,
    cost_per_m2_gfa        NUMERIC(24, 6),
    cost_per_site_area     NUMERIC(24, 6),
    cost_per_floor         NUMERIC(24, 6),
    UNIQUE (project_id, system_id)
);

-- ---------- Precomputed KPIs (Phase 2 dashboards) ----------
CREATE TABLE IF NOT EXISTS project_metrics (
    project_id              BIGINT PRIMARY KEY REFERENCES projects (project_id) ON DELETE CASCADE,
    total_discipline_cost   NUMERIC(24, 6),
    total_plumbing_cost     NUMERIC(24, 6),
    cost_per_m2_gfa       NUMERIC(24, 6),
    cost_per_floor        NUMERIC(24, 6),
    pipe_length_per_m2    NUMERIC(24, 6),
    valves_per_floor      NUMERIC(24, 6),
    sprinkler_heads_per_m2 NUMERIC(24, 6),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
