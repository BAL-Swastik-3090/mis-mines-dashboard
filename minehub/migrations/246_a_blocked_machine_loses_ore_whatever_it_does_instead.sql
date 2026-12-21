-- 246  A blocked machine loses ore whatever it does instead
--
-- WHAT 245 GOT WRONG. equipment_diversion.worked_material was constrained to
-- ORE or OB, and the hours were charged only for shifts where the machine
-- moved the material that column named. The mine's reality is wider: an
-- excavator blocked from its ore face goes onto whatever work exists --
-- overburden, de-silting, boulder, rehandling. The ore it did not dig is the
-- same tonnage whichever of those it did instead.
--
-- Found the first time the screen was used in anger. TATA-470(2) and
-- TATA-470(7) were declared diverted from 15 December 2026 and charged
-- NOTHING, because across all nine of their shifts that carry any material at
-- all they moved SILT, not OB. 37.60 hours of lost ore excavation read as
-- zero, and the matrix was right by its own rule and useless by the mine's.
--
-- THE RULE NOW. A shift is charged when the machine moved ANY material that
-- is not its planned one, apportioned exactly as before:
--
--     charged hours = run hours x non-planned qty / (non-planned + planned)
--
-- "Planned" is dsr_material_column.material_category_id -- 1 is ore, 2 is
-- overburden -- so the categories are the mine's and a column added later
-- falls on the correct side without any code changing.
--
-- WHY worked_material BECOMES NULLABLE AND INFORMATIONAL. It no longer
-- decides anything. What the machine actually did is read from the Daily
-- Shift Report shift by shift, which is the only place that knows, and which
-- can say SILT on Monday and OB on Tuesday under one declaration. A column
-- that must be filled in, is never read, and was wrong on both live rows
-- (they said OB and the machines were on silt) is worse than no column: it
-- reads as authoritative on screen. It stays, nullable, for a declarer who
-- wants to record what they expected.
--
-- The CHECK that nominal and worked must differ goes with it -- it cannot
-- hold against a NULL, and it was guarding a field that no longer governs.
--
-- NOTHING IS RECOMPUTED BY THIS FILE. The hours are derived at read time, so
-- every window reopens on the new rule the moment this is applied. The two
-- live declarations keep their reason, their machine and their dates.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

ALTER TABLE equipment_diversion
    DROP CONSTRAINT IF EXISTS chk_equipment_diversion_worked;

ALTER TABLE equipment_diversion
    DROP CONSTRAINT IF EXISTS chk_equipment_diversion_differ;

ALTER TABLE equipment_diversion
    ALTER COLUMN worked_material DROP NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'chk_equipment_diversion_worked_note') THEN
        ALTER TABLE equipment_diversion
          ADD CONSTRAINT chk_equipment_diversion_worked_note
          CHECK (worked_material IS NULL OR worked_material <> nominal_material);
    END IF;
END $$;

COMMENT ON COLUMN equipment_diversion.worked_material IS
    'Informational only, and may be NULL. What the machine actually worked is '
    'read from the Daily Shift Report per shift; the charge counts ANY material '
    'that is not the planned one. See migration 246.';

COMMENT ON COLUMN equipment_diversion.nominal_material IS
    'What the machine is planned for, and therefore the material whose loss is '
    'charged. This is the only material column the calculation reads.';
