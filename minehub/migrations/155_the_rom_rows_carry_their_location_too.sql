-- 155 ─ The ROM rows carry their location too, and all four tables agree on
--       what to call it
--
-- PHASE 2 of the Location Master. 151 built the master and the map; 154 gave
-- the two excavation tables a column filled from it. This does the same for
-- the two ROM tables, and settles a naming problem 154 left behind.
--
-- ── WHY THE COLUMN CANNOT BE CALLED location_id ────────────────────────────
-- Because mines_rom_entry and mines_rom_stack_line already HAVE a column
-- called location_id, and it means something else entirely:
--
--     mines_rom_entry.location_id      integer -> mines_rom_location
--     mines_rom_stack_line.location_id integer -> mines_rom_location
--
-- It names a row in the five-row ROM list, not a place on the master. Adding
-- a second column of the same name is impossible, and -- worse -- anyone
-- reading a query that joined on "location_id" would have no way to tell
-- which of the two was meant. This is the same collision 151's header
-- describes between face_no and location_id, except here the two keys have
-- the same NAME as well as the same shape.
--
-- ── SO ALL FOUR TABLES ARE RENAMED TO ONE NAME ─────────────────────────────
-- 154 called it location_id on excavation_plan and day_wise_excavation, which
-- was unambiguous there -- those tables key their face as loc_id. But the ROM
-- tables cannot use that name, so the project was about to end up with the
-- same fact under two names, which is precisely the kind of thing somebody
-- writing a cross-module query gets wrong once and never trusts again.
--
-- Cross-module queries are the entire point of this work. So the excavation
-- columns are renamed to match, and every table that answers the question
-- "which place on the master is this row" answers it in a column called
-- master_location_id.
--
-- Renaming now costs nothing: the column is two days old, holds only values
-- derived from location_source_link, and nothing outside the Location Master
-- service reads it yet. In a month it would mean finding every reader.
--
-- ── FILLED THE SAME WAY, FROM CONFIRMED LINKS ONLY ─────────────────────────
-- A trigger, for the reason 154 gives: the value is a pure function of the
-- row's own key and location_source_link, several modules write these tables,
-- and the write site somebody forgets produces a silently wrong row rather
-- than a loud error.
--
-- The ROM tables resolve through mines_rom_location rather than mine_face, so
-- they get their own trigger function. NULL still means "the mine has not
-- said which place this is", never "this row has no location".

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ── one name, on the two tables 154 touched ────────────────────────────────
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
              WHERE table_schema='minehub' AND table_name='excavation_plan'
                AND column_name='location_id')
     AND NOT EXISTS (SELECT 1 FROM information_schema.columns
              WHERE table_schema='minehub' AND table_name='excavation_plan'
                AND column_name='master_location_id') THEN
    ALTER TABLE excavation_plan RENAME COLUMN location_id TO master_location_id;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
              WHERE table_schema='minehub' AND table_name='day_wise_excavation'
                AND column_name='location_id')
     AND NOT EXISTS (SELECT 1 FROM information_schema.columns
              WHERE table_schema='minehub' AND table_name='day_wise_excavation'
                AND column_name='master_location_id') THEN
    ALTER TABLE day_wise_excavation
      RENAME COLUMN location_id TO master_location_id;
  END IF;
END $$;

-- 154's function names the column, so it is replaced rather than left
-- pointing at a column that no longer exists.
CREATE OR REPLACE FUNCTION minehub.excavation_location_from_face()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  SELECT s.location_id INTO NEW.master_location_id
    FROM minehub.location_source_link s
   WHERE s.source_table = 'mine_face'
     AND s.source_id    = NEW.loc_id
     AND s.status       = 'CONFIRMED';
  RETURN NEW;
END $$;


-- ── the ROM tables ─────────────────────────────────────────────────────────
ALTER TABLE mines_rom_entry
  ADD COLUMN IF NOT EXISTS master_location_id bigint;
ALTER TABLE mines_rom_stack_line
  ADD COLUMN IF NOT EXISTS master_location_id bigint;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conname = 'mines_rom_entry_master_location_fkey') THEN
    ALTER TABLE mines_rom_entry
      ADD CONSTRAINT mines_rom_entry_master_location_fkey
      FOREIGN KEY (master_location_id) REFERENCES location(location_id);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conname = 'mines_rom_stack_line_master_location_fkey') THEN
    ALTER TABLE mines_rom_stack_line
      ADD CONSTRAINT mines_rom_stack_line_master_location_fkey
      FOREIGN KEY (master_location_id) REFERENCES location(location_id);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_mines_rom_entry_master_location
    ON mines_rom_entry (master_location_id) WHERE master_location_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_mines_rom_stack_line_master_location
    ON mines_rom_stack_line (master_location_id)
       WHERE master_location_id IS NOT NULL;


-- ── what master_location_id means for a ROM row ────────────────────────────
CREATE OR REPLACE FUNCTION minehub.rom_location_from_rom_location()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  -- mines_rom_stack_line.location_id is nullable (shifting material is not
  -- ROM and carries no location), so NEW.location_id may be NULL here and
  -- the lookup simply finds nothing. That is correct: no ROM location means
  -- no master location.
  SELECT s.location_id INTO NEW.master_location_id
    FROM minehub.location_source_link s
   WHERE s.source_table = 'mines_rom_location'
     AND s.source_id    = NEW.location_id
     AND s.status       = 'CONFIRMED';
  RETURN NEW;
END $$;

COMMENT ON FUNCTION minehub.rom_location_from_rom_location() IS
  'Fills master_location_id from the ROM location, via location_source_link. '
  'NULL means the mine has not yet said which place that ROM location is.';

DROP TRIGGER IF EXISTS trg_mines_rom_entry_location ON mines_rom_entry;
CREATE TRIGGER trg_mines_rom_entry_location
  BEFORE INSERT OR UPDATE OF location_id ON mines_rom_entry
  FOR EACH ROW EXECUTE FUNCTION minehub.rom_location_from_rom_location();

DROP TRIGGER IF EXISTS trg_mines_rom_stack_line_location ON mines_rom_stack_line;
CREATE TRIGGER trg_mines_rom_stack_line_location
  BEFORE INSERT OR UPDATE OF location_id ON mines_rom_stack_line
  FOR EACH ROW EXECUTE FUNCTION minehub.rom_location_from_rom_location();


-- ── what is already filed ──────────────────────────────────────────────────
UPDATE mines_rom_entry e
   SET master_location_id = s.location_id
  FROM minehub.location_source_link s
 WHERE s.source_table = 'mines_rom_location'
   AND s.status       = 'CONFIRMED'
   AND s.source_id    = e.location_id
   AND e.master_location_id IS DISTINCT FROM s.location_id;

UPDATE mines_rom_stack_line l
   SET master_location_id = s.location_id
  FROM minehub.location_source_link s
 WHERE s.source_table = 'mines_rom_location'
   AND s.status       = 'CONFIRMED'
   AND s.source_id    = l.location_id
   AND l.master_location_id IS DISTINCT FROM s.location_id;


COMMENT ON COLUMN mines_rom_entry.master_location_id IS
  'The place on the Location Master. NULL until the mine says which place '
  'this ROM location is. location_id remains the mines_rom_location row.';
COMMENT ON COLUMN mines_rom_stack_line.master_location_id IS
  'The place on the Location Master. NULL until the mine says which place '
  'this ROM location is. location_id remains the mines_rom_location row.';
COMMENT ON COLUMN excavation_plan.master_location_id IS
  'The place on the Location Master, where the mine has said which place this '
  'face is. NULL until then. loc_id remains the face number every reader uses.';
COMMENT ON COLUMN day_wise_excavation.master_location_id IS
  'The place on the Location Master, where the mine has said which place this '
  'face is. NULL until then. loc_id remains the face number every reader uses.';
