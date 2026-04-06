-- Prodesign hierarchy: decoded Ref model (dual representation). See tools/boq_ref_decode.py.
-- hierarchy_level values: section, preambles, location, system, cgd, measured_item, unknown

ALTER TABLE boq_lines
    ADD COLUMN IF NOT EXISTS hierarchy_level TEXT,
    ADD COLUMN IF NOT EXISTS parent_ref TEXT,
    ADD COLUMN IF NOT EXISTS section_ref TEXT,
    ADD COLUMN IF NOT EXISTS location_ref TEXT,
    ADD COLUMN IF NOT EXISTS system_ref TEXT,
    ADD COLUMN IF NOT EXISTS cgd_ref TEXT,
    ADD COLUMN IF NOT EXISTS is_structural_row BOOLEAN,
    ADD COLUMN IF NOT EXISTS is_commercial_row BOOLEAN,
    ADD COLUMN IF NOT EXISTS decode_status TEXT,
    ADD COLUMN IF NOT EXISTS decode_notes TEXT;

COMMENT ON COLUMN boq_lines.hierarchy_level IS 'Prodesign 6-level model: section|preambles|location|system|cgd|measured_item|unknown';
COMMENT ON COLUMN boq_lines.decode_status IS 'ok | broken_chain | ambiguous_ref | level_mismatch | empty_ref';

ALTER TABLE boq_lines DROP CONSTRAINT IF EXISTS chk_boq_lines_hierarchy_level;
ALTER TABLE boq_lines ADD CONSTRAINT chk_boq_lines_hierarchy_level CHECK (
    hierarchy_level IS NULL
    OR hierarchy_level IN (
        'section', 'preambles', 'location', 'system', 'cgd', 'measured_item', 'unknown'
    )
);

CREATE INDEX IF NOT EXISTS idx_boq_lines_hierarchy_level ON boq_lines (hierarchy_level)
    WHERE hierarchy_level IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_boq_lines_decode_status ON boq_lines (decode_status)
    WHERE decode_status IS NOT NULL AND decode_status <> 'ok';
