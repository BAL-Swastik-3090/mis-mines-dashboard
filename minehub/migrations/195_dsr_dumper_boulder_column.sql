-- 195 · Daily Shift Report — a BOULDER column for dumpers
-- ===========================================================================
--
-- The mine's dumper block needs a BOULDER trips column, right after
-- REHANDLING BOULDER.
--
-- dsr_material_column
--   'BOULDER_DUMPER'  new, label BOULDER, dumpers only, in the same material
--                     category as the equipment block's BOULDER/RH column,
--                     sort order 58 (after REHANDLING BOULDER at 57, before
--                     TAILING at 60).
--
-- Why a new code and not the existing 'BOULDER': that column is the equipment
-- block's BOULDER/RH. Turning it on for dumpers would put it before the
-- rehandling columns, and relabelling it would change the equipment sheet's
-- header too. A dumper-only column leaves the equipment block exactly as it is.
--
-- The form, its totals and the Excel download read the columns from this
-- table, so no application change goes with it. Nothing here touches any
-- other section's table.
--
-- 190-192 were already claimed when this was written; 195 leaves room.
--
-- Safe to run twice. No BEGIN / COMMIT: it can be rehearsed in a transaction.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

INSERT INTO dsr_material_column (column_code, label, material_category_id, material_id, shift_log_column,
                                 uom, for_equipment, for_dumper, sort_order, is_active)
SELECT 'BOULDER_DUMPER', 'BOULDER', c.material_category_id, NULL, NULL,
       'TRIPS', false, true, 58, true
  FROM material_category c
 WHERE c.code = 'REHANDLING'
ON CONFLICT (column_code) DO NOTHING;
