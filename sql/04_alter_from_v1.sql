-- Use only if you already applied an older 02_schema.sql (boq_lines without project_id).
-- New installs should run the current 02_schema.sql only.

ALTER TABLE boq_lines ADD COLUMN IF NOT EXISTS project_id BIGINT REFERENCES projects (project_id) ON DELETE CASCADE;
UPDATE boq_lines bl
SET project_id = sd.project_id
FROM source_documents sd
WHERE bl.source_document_id = sd.source_document_id AND bl.project_id IS NULL;
-- After backfill, enforce NOT NULL in your environment if desired:
-- ALTER TABLE boq_lines ALTER COLUMN project_id SET NOT NULL;
