-- 140 · A stack says what material it is
-- ===========================================================================
--
-- mines_rom_stack has carried no grade, stream or destination since it was
-- built. Every stack in it came off the ROM parcels of the pit, so nothing
-- needed to distinguish them. The COB plant's concentrate is stacked and
-- despatched the same way, under the same number series, and it is a
-- different material entirely.
--
-- ── WHY IT CANNOT BE DERIVED ────────────────────────────────────────────────
-- The obvious shortcut is to band the stack on its own assay, and AMIRA did
-- exactly that as a stopgap: anything under 40% Cr2O3 was read as COB's. It
-- is wrong in both directions. The mine's own COB stack 4441 assays 37.47%,
-- which that rule bands as LOW GRADE ORE; and a genuinely low-grade ore stack
-- would be banded as concentrate. COB is a PRODUCT -- what the plant made --
-- not a position on the grade scale. It has to be recorded, not inferred.
--
-- ── THE VOCABULARY IS THE ONE THE PLATFORM ALREADY USES ─────────────────────
-- HG, MG, LG, COB: the same four values mines_stock_entry.grade holds, so a
-- stack and the stock it becomes can be compared without a translation table.
-- The bands behind HG/MG/LG are the mine's own royalty classes, from the
-- Contribution sheet of its accounting workbook:
--
--     High Grade      Cr2O3 >= 52
--     Medium Grade    Cr2O3 40 to 52
--     Low Grade       Cr2O3 <  40
--     Concentrate     the COB plant's product, at whatever grade it runs
--
-- ── A COB STACK HAS NO LINES, AND THAT IS THE POINT ─────────────────────────
-- An ore stack is an assembly: its lines are the ROM parcels that went into
-- it, each with a date, a shift, a location and an assay, and the stack's
-- figures are built from them. A COB stack has none of that -- it did not come
-- out of the pit, so there is no production date, no shift and no parcel to
-- point at. The mine records one line of figures for the whole stack:
--
--     19.11.26   stack 4441   405.960 MT   Cr2O3 37.47   FeO 26.55
--
-- So the four figures live on the HEADER for COB, and the CHECK below makes
-- the two shapes mutually exclusive: a COB stack must carry them, an ore stack
-- must leave them empty and carry lines instead.
--
-- The other half of that rule -- that a COB stack has no line rows and an ore
-- stack has at least one -- cannot be a CHECK, because a CHECK cannot count
-- children. It is enforced in routers/rom_stack.py. Said here so the next
-- person looks there rather than concluding the database forgot.
--
-- RATIO IS NOT STORED. It is (Cr2O3 x 0.6843) / (FeO x 0.7773) and the form
-- already computes it; the mine's own sheet quotes 1.25 for 4441 where the
-- formula gives 1.2424, which is exactly what storing a derived number buys.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── the column ─────────────────────────────────────────────────────────────
-- Added nullable, backfilled from each stack's own lines, and only then made
-- NOT NULL. A DEFAULT would have put the same guess on all nine existing
-- stacks; deriving it means each one is labelled from the material actually
-- in it.
ALTER TABLE mines_rom_stack ADD COLUMN IF NOT EXISTS material_type text;

-- ── the figures a COB stack carries in place of lines ──────────────────────
ALTER TABLE mines_rom_stack ADD COLUMN IF NOT EXISTS qty_mt       numeric(12,3);
ALTER TABLE mines_rom_stack ADD COLUMN IF NOT EXISTS cr2o3_pct    numeric(6,3);
ALTER TABLE mines_rom_stack ADD COLUMN IF NOT EXISTS feo_pct      numeric(6,3);
ALTER TABLE mines_rom_stack ADD COLUMN IF NOT EXISTS moisture_pct numeric(6,3);

COMMENT ON COLUMN mines_rom_stack.material_type IS
  'HG / MG / LG / COB -- the same vocabulary as mines_stock_entry.grade. '
  'COB is the plant''s concentrate and is recorded, never derived from assay.';
COMMENT ON COLUMN mines_rom_stack.qty_mt IS
  'COB stacks only: the whole stack, which has no lines to sum.';

-- ── backfill, from each stack's own lines ──────────────────────────────────
UPDATE mines_rom_stack s
   SET material_type = b.band
  FROM (
      SELECT l.stack_id,
             CASE WHEN SUM(l.cr2o3_pct * l.qty_mt) / NULLIF(SUM(l.qty_mt), 0) >= 52
                       THEN 'HG'
                  WHEN SUM(l.cr2o3_pct * l.qty_mt) / NULLIF(SUM(l.qty_mt), 0) >= 40
                       THEN 'MG'
                  ELSE 'LG'
             END AS band
        FROM mines_rom_stack_line l
       GROUP BY l.stack_id
  ) b
 WHERE b.stack_id = s.stack_id
   AND s.material_type IS NULL;

-- A stack with no lines at all cannot be banded and cannot be assumed. There
-- are none today; if one appears, this migration must not silently guess it.
DO $$
DECLARE n integer;
BEGIN
    SELECT count(*) INTO n FROM minehub.mines_rom_stack WHERE material_type IS NULL;
    IF n > 0 THEN
        RAISE EXCEPTION
            '% stack(s) have no lines to band from; label them before running this',
            n;
    END IF;
END $$;

ALTER TABLE mines_rom_stack ALTER COLUMN material_type SET NOT NULL;

-- ── the rules ──────────────────────────────────────────────────────────────
ALTER TABLE mines_rom_stack
  DROP CONSTRAINT IF EXISTS chk_mines_rom_stack_material_type;
ALTER TABLE mines_rom_stack
  ADD CONSTRAINT chk_mines_rom_stack_material_type
  CHECK (material_type IN ('HG', 'MG', 'LG', 'COB'));

-- The two shapes, made mutually exclusive. A COB stack carries its figures
-- because it has no lines; an ore stack leaves them empty because its lines
-- are the figures, and a second place to hold a tonnage is a second answer.
ALTER TABLE mines_rom_stack
  DROP CONSTRAINT IF EXISTS chk_mines_rom_stack_cob_figures;
ALTER TABLE mines_rom_stack
  ADD CONSTRAINT chk_mines_rom_stack_cob_figures
  CHECK (
      (material_type = 'COB'
       AND qty_mt IS NOT NULL AND cr2o3_pct IS NOT NULL AND feo_pct IS NOT NULL)
   OR (material_type <> 'COB'
       AND qty_mt IS NULL AND cr2o3_pct IS NULL
       AND feo_pct IS NULL AND moisture_pct IS NULL)
  );

ALTER TABLE mines_rom_stack
  DROP CONSTRAINT IF EXISTS chk_mines_rom_stack_header_ranges;
ALTER TABLE mines_rom_stack
  ADD CONSTRAINT chk_mines_rom_stack_header_ranges
  CHECK (
      (qty_mt       IS NULL OR qty_mt > 0)
  AND (cr2o3_pct    IS NULL OR (cr2o3_pct    >= 0 AND cr2o3_pct    <= 100))
  AND (feo_pct      IS NULL OR (feo_pct      >= 0 AND feo_pct      <= 100))
  AND (moisture_pct IS NULL OR (moisture_pct >= 0 AND moisture_pct <= 100))
  );

-- Reading a chain means reading one material across a window, every time.
CREATE INDEX IF NOT EXISTS idx_mines_rom_stack_material
    ON mines_rom_stack (material_type, created_on DESC);
