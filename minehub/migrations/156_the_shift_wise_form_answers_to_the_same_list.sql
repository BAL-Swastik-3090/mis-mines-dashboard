-- 156 ─ The shift-wise form answers to the same list as everything else
--
-- PHASE 4 of the Location Master, and the last of the four forms. 151 built
-- the master, the alias list and the source map; 154 and 155 gave the two
-- excavation tables and the two ROM tables a master_location_id filled from
-- that map by a trigger. This brings in the shift-wise daily status report.
--
-- ── THE TABLES THIS TOUCHES WERE NOT BUILT HERE ────────────────────────────
-- minehub.dsr_location and minehub.dsr_unit_shift are part of a DSR module
-- that does not exist in this repository. They were created against the
-- shared database on 9 December 2026, stamped entry_id 'MIGRATION_153' and
-- 'MIGRATION_152', and there is no file for either in minehub/migrations/ on
-- any branch and nothing in minehub.schema_migration. Somebody else is
-- building that module straight against corpappdb -- the exact failure
-- CLAUDE.md opens with.
--
-- CLAUDE.md's rule is not about who wrote a table, it is about whether the
-- branch that reads it declares it. After this file the Location Master
-- reads dsr_location and writes dsr_unit_shift, so both must be declared --
-- and they are, by migrations 152 and 153 on the branch that built the DSR
-- module, merged here before this file was trimmed.
--
-- This file carried recovered CREATE TABLEs for four of those tables while
-- they were undeclared. They are gone now that the originals are in the
-- tree: two definitions of one table is the thing the rule exists to stop,
-- and the originals win -- they are what their author wrote, not a reading
-- of the live database taken afterwards. Before removing them, both files
-- were built into a throwaway schema and compared to minehub column by
-- column: all nine dsr_* tables match, apart from the three things this
-- file adds below.
--
-- 152 and 153 therefore have to run BEFORE this one, which they do by
-- number. Everything this file adds is additive and reversible: one
-- nullable column on dsr_unit_shift, its foreign key, its index and its
-- trigger. The table holds 0 rows today, so nothing the other module has
-- written can be disturbed.
--
-- The alternative was to leave the shift-wise form out of the Location
-- Master until its owner is found, and let it ship writing free text into a
-- fourth list of place names. That is how the mine ended up with three.
--
-- ── WHY THE SOURCE ROW IS dsr_location AND NOT THE TEXT ────────────────────
-- dsr_unit_shift.location is a varchar, not a key. But dsr_location is a
-- 20-row list with the same 20 names the mine gave for this form, so the
-- form is picking from a list even though the column does not say so.
--
-- That makes dsr_location the third source master, placed onto location the
-- same way mine_face and mines_rom_location are, and the trigger resolves
-- the free text to a dsr_location row by name before following the link. A
-- wording the list does not hold resolves to NULL, which is correct: it is
-- a place the master has never been told about.
--
-- The match is a plain lower(btrim(...)) equality, NOT the normalisation
-- rule in mine_face_resolve. That rule is Python and must stay there -- see
-- that module -- and the database must not hold a second, slightly
-- different copy of it. Here it costs nothing: both sides of the comparison
-- come from the same 20-row list.
--
-- ── NO LINKS ARE SEEDED ────────────────────────────────────────────────────
-- All 20 dsr_location names already resolve to a master location through the
-- aliases 151 seeded, so it would be one INSERT ... SELECT to link them all
-- and declare the phase finished.
--
-- Those aliases are SEEDED, not CONFIRMED -- they are a reading of the
-- mine's own list, not the mine's answer. Three of them are precisely the
-- merges still waiting on the mine: 'Pit Bottom East' onto location 4
-- 'East', 'Pit Bottom West' onto 7 'West', and 'Pit Bottom' onto 3 'Bottom'.
-- Linking those here would answer, in a migration, the question the Location
-- Master screen exists to ask.
--
-- So the 20 rows arrive UNPLACED, each carrying its alias suggestion, and
-- somebody at the mine accepts them on the screen. Suggest, never decide.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ── the source map admits a third master ───────────────────────────────────
ALTER TABLE location_source_link
  DROP CONSTRAINT IF EXISTS location_source_link_source_table_check;

ALTER TABLE location_source_link
  ADD CONSTRAINT location_source_link_source_table_check
  CHECK (source_table IN ('mine_face', 'mines_rom_location', 'dsr_location'));


-- ── the shift row carries the master place ─────────────────────────────────
ALTER TABLE dsr_unit_shift
  ADD COLUMN IF NOT EXISTS master_location_id bigint;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conrelid = 'minehub.dsr_unit_shift'::regclass
                    AND conname  = 'dsr_unit_shift_master_location_id_fkey') THEN
    ALTER TABLE dsr_unit_shift
      ADD CONSTRAINT dsr_unit_shift_master_location_id_fkey
      FOREIGN KEY (master_location_id) REFERENCES location(location_id);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_dsr_unit_shift_master_location
    ON dsr_unit_shift (master_location_id)
 WHERE master_location_id IS NOT NULL;


-- ── filled on every write, like 154 and 155 ────────────────────────────────
-- The value is a pure function of this row's own location text and the
-- source map. Two writers already exist for this table (mines_app and
-- pems_sync) and both can read location_source_link, so neither needs the
-- rule copied into it -- and neither can forget it.
CREATE OR REPLACE FUNCTION minehub.dsr_shift_location_from_text()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  SELECT s.location_id INTO NEW.master_location_id
    FROM minehub.dsr_location d
    JOIN minehub.location_source_link s
      ON s.source_table = 'dsr_location'
     AND s.source_id    = d.location_id
     AND s.status       = 'CONFIRMED'
   WHERE lower(btrim(d.name)) = lower(btrim(NEW.location));
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_dsr_unit_shift_location ON dsr_unit_shift;
CREATE TRIGGER trg_dsr_unit_shift_location
  BEFORE INSERT OR UPDATE OF location ON dsr_unit_shift
  FOR EACH ROW EXECUTE FUNCTION minehub.dsr_shift_location_from_text();


-- ── the rows already filed ─────────────────────────────────────────────────
-- Nil today: dsr_unit_shift holds 0 rows. Kept so the file is correct if it
-- is applied after the DSR module starts writing.
UPDATE dsr_unit_shift t
   SET master_location_id = s.location_id
  FROM minehub.dsr_location d
  JOIN minehub.location_source_link s
    ON s.source_table = 'dsr_location'
   AND s.source_id    = d.location_id
   AND s.status       = 'CONFIRMED'
 WHERE lower(btrim(d.name)) = lower(btrim(t.location))
   AND t.master_location_id IS DISTINCT FROM s.location_id;


COMMENT ON COLUMN dsr_unit_shift.master_location_id IS
  'The place on minehub.location this shift row happened at, resolved from '
  'the free-text location through dsr_location and location_source_link by '
  'trigger. NULL means the mine has not placed that wording on the master, '
  'never that the row has no location. Migration 156.';
