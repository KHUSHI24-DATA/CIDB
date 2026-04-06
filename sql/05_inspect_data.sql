-- CIDB: browse everything loaded from Prodesign + BOQ + pgvector
-- Run in psql:  psql %DATABASE_URL% -f sql/05_inspect_data.sql
-- Or paste sections into DBeaver / pgAdmin.

-- ---------- Row counts (quick health check) ----------
SELECT 'section_catalog' AS tbl, COUNT(*)::bigint AS n FROM section_catalog
UNION ALL SELECT 'cgd_catalog', COUNT(*) FROM cgd_catalog
UNION ALL SELECT 'cgd_dictionary_rules', COUNT(*) FROM cgd_dictionary_rules
UNION ALL SELECT 'systems', COUNT(*) FROM systems
UNION ALL SELECT 'component_categories', COUNT(*) FROM component_categories
UNION ALL SELECT 'materials', COUNT(*) FROM materials
UNION ALL SELECT 'installation_locations', COUNT(*) FROM installation_locations
UNION ALL SELECT 'floor_types', COUNT(*) FROM floor_types
UNION ALL SELECT 'projects', COUNT(*) FROM projects
UNION ALL SELECT 'source_documents', COUNT(*) FROM source_documents
UNION ALL SELECT 'boq_lines', COUNT(*) FROM boq_lines
UNION ALL SELECT 'boq_lines (priced)', COUNT(*) FROM boq_lines WHERE is_priced_line
UNION ALL SELECT 'boq_line_embeddings', COUNT(*) FROM boq_line_embeddings
UNION ALL SELECT 'project_system_costs', COUNT(*) FROM project_system_costs
UNION ALL SELECT 'project_metrics', COUNT(*) FROM project_metrics
UNION ALL SELECT 'price_index', COUNT(*) FROM price_index
UNION ALL SELECT 'exchange_rates', COUNT(*) FROM exchange_rates
ORDER BY tbl;

-- ---------- Prodesign: New list of sections ----------
SELECT discipline, section_code, section_name, LEFT(scope_intent, 80) AS scope_preview
FROM section_catalog
ORDER BY discipline, section_code
LIMIT 50;

-- ---------- Prodesign: Mechanical / Plumbing / Electrical catalogue (cgd_catalog) ----------
SELECT discipline, section_code, system_name, cgd_code, cgd_description
FROM cgd_catalog
ORDER BY discipline, section_code, functional_order NULLS LAST, cgd_catalog_id
LIMIT 80;

SELECT discipline, COUNT(*) AS rows_per_discipline FROM cgd_catalog GROUP BY discipline ORDER BY discipline;

-- ---------- Prodesign: CDG Dictionary ----------
SELECT domain, cgd_code_raw, cgd_title, rule_type, LEFT(content, 100) AS content_preview
FROM cgd_dictionary_rules
ORDER BY cgd_code_raw, cgd_dictionary_id
LIMIT 40;

-- ---------- Systems master (from sections) ----------
SELECT system_code, system_name, system_group, discipline FROM systems ORDER BY discipline, system_code;

-- ---------- BOQ: documents and priced lines view ----------
SELECT project_id, project_name, country, gfa_m2, project_year FROM projects ORDER BY project_id;

SELECT file_name, discipline, imported_at FROM source_documents ORDER BY project_id, file_name;

SELECT project_name, file_name, COUNT(*) FILTER (WHERE is_priced_line) AS priced,
       COUNT(*) AS all_rows
FROM boq_lines bl
JOIN projects p ON p.project_id = bl.project_id
JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
GROUP BY p.project_name, sd.file_name
ORDER BY p.project_name, sd.file_name;

-- Priced items only (same as view boq_items, sample)
SELECT bi.boq_item_id, bi.project_id, bi.ref_code,
       LEFT(bi.item_description_raw, 90) AS desc_preview,
       bi.unit, bi.quantity, bi.unit_rate_raw, bi.total_cost_raw, bi.inferred_section_code
FROM boq_items bi
ORDER BY bi.boq_item_id
LIMIT 30;

-- ---------- Aggregates (after refresh functions) ----------
SELECT * FROM project_system_costs ORDER BY project_id, system_id LIMIT 30;

SELECT * FROM project_metrics ORDER BY project_id;

-- ---------- pgvector: extension + column type ----------
SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'pgcrypto');

-- Embedding dimensions (should match your model, e.g. 1536)
SELECT model_name, vector_dims(embedding) AS dims, COUNT(*) AS n
FROM boq_line_embeddings
GROUP BY model_name, vector_dims(embedding);

-- Sample: embedding exists but do not print full vector (huge)
SELECT e.boq_line_id, e.model_name, LEFT(bl.description, 100) AS text_preview
FROM boq_line_embeddings e
JOIN boq_lines bl ON bl.boq_line_id = e.boq_line_id
ORDER BY e.boq_line_id
LIMIT 15;

-- ---------- pgvector: nearest neighbours (cosine distance) to first embedded row
WITH anchor AS (
    SELECT boq_line_id, embedding
    FROM boq_line_embeddings
    ORDER BY boq_line_id
    LIMIT 1
)
SELECT bl.boq_line_id,
       LEFT(bl.description, 120) AS description,
       e.embedding <=> anchor.embedding AS cosine_distance
FROM boq_line_embeddings e
JOIN boq_lines bl ON bl.boq_line_id = e.boq_line_id
CROSS JOIN anchor
WHERE bl.boq_line_id <> anchor.boq_line_id
ORDER BY e.embedding <=> anchor.embedding
LIMIT 10;

-- ---------- pgvector: nearest catalogue rows to one BOQ line (no catalogue table vectors yet)
-- If you add embeddings for cgd_catalog.explanatory_note, join similarly.
-- Today: compare BOQ embedding to other BOQ embeddings only (see query above).
