-- Prodesign: Ref "decimal depth" = segment count in ref_code (structural key). See hierarchy standard Rev 0.
-- Used with hierarchy_level / parent_ref from 07_boq_hierarchy.sql for analytics and SQL filters.

ALTER TABLE boq_lines
  ADD COLUMN IF NOT EXISTS ref_depth INTEGER
  GENERATED ALWAYS AS (
    CASE
      WHEN ref_code IS NULL OR trim(ref_code) = '' THEN NULL::integer
      ELSE array_length(string_to_array(trim(ref_code), '.'), 1)
    END
  ) STORED;

COMMENT ON COLUMN boq_lines.ref_depth IS
  'Dot-segment count of ref_code; aligns with Prodesign fixed depth model (section→…→measured item).';

CREATE INDEX IF NOT EXISTS idx_boq_lines_ref_depth ON boq_lines (ref_depth)
  WHERE ref_depth IS NOT NULL;
