-- 181 · Daily Shift Report — rehandling split into SILT and BOULDER
-- ===========================================================================
--
-- The dumper block had one REHANDLING MATERIAL column. The mine records
-- rehandled silt and rehandled boulder separately.
--
-- dsr_material_column
--   'REHANDLING'          relabelled REHANDLING SILT. The code, its material
--                         (Rehandling) and its place are unchanged, so any
--                         figures already filed under it stay where they are.
--   'REHANDLING_BOULDER'  new, REHANDLING BOULDER, dumpers only like the
--                         column above, in the Rehandling material category,
--                         sort order 57 (after REHANDLING SILT at 55, before
--                         TAILING at 60).
--
-- The form, its totals and the Excel download read the columns from this
-- table, so no application change goes with it. Nothing here touches any
-- other section's table.
--
-- Safe to run twice. No BEGIN / COMMIT: it can be rehearsed in a transaction.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

UPDATE dsr_material_column
   SET label = 'REHANDLING SILT'
 WHERE column_code = 'REHANDLING' AND label = 'REHANDLING MATERIAL';

INSERT INTO dsr_material_column (column_code, label, material_category_id, material_id, shift_log_column,
                                 uom, for_equipment, for_dumper, sort_order, is_active)
SELECT 'REHANDLING_BOULDER', 'REHANDLING BOULDER', c.material_category_id, NULL, NULL,
       'TRIPS', false, true, 57, true
  FROM material_category c
 WHERE c.code = 'REHANDLING'
ON CONFLICT (column_code) DO NOTHING;
