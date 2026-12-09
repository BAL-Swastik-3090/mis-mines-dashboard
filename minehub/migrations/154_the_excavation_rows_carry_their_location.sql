-- 154 ─ The excavation plan and the day-wise rows carry their location
--
-- PHASE 3 of the Location Master. Migration 151 built the master and the map
-- saying which mine_face is which location. This is where the excavation
-- tables start answering to it.
--
-- ── WHAT THIS DOES NOT DO ──────────────────────────────────────────────────
-- It does not replace loc_id. Both tables go on carrying the face number they
-- have always carried, every reader goes on reading it, and nothing about the
-- screens changes. location_id is added BESIDE it and filled only where
-- somebody has said, on the Location Master screen, that a face is a
-- particular place.
--
-- That restraint is the point. Two of the seventeen faces are placed today.
-- The three biggest -- West ore&ob at 1,737 rows, East ore&ob at 745, East ob
-- at 121 -- resolve by name onto PIT West and PIT East, which already answer
-- for Pit Bottom West and Pit Bottom East. Whether those are the same ground
-- is a question for the mine. A migration that guessed would write the guess
-- into 6,873 rows and leave nothing to show it had been a guess.
--
-- So location_id is NULL for a face nobody has placed, and it fills itself as
-- the mine places them. A report may group by it and know that a NULL means
-- "not yet decided" rather than "no location".
--
-- ── WHY A TRIGGER AND NOT CODE AT EVERY WRITE SITE ─────────────────────────
-- location_id is a pure function of loc_id and location_source_link: there is
-- exactly one right answer and no judgement in it. Eleven modules read these
-- tables and several write them, so setting it by hand at each INSERT would
-- mean the same three lines copied into every one of them, and the first
-- writer anybody forgets produces a row that is silently wrong rather than
-- loudly broken. minehub already uses triggers for exactly this kind of
-- derived value (trg_location_updated and a dozen like it).
--
-- Placing a face LATER is handled in the application, not here: the Location
-- Master's link endpoint backfills the rows for that face, and un-placing
-- nulls them again. A trigger cannot see that event; it only fires on writes
-- to these tables.
--
-- ── AND THE FOREIGN KEY day_wise_excavation NEVER HAD ──────────────────────
-- excavation_plan has had excavation_plan_face_fkey since migration 130.
-- day_wise_excavation was left without one, and it shows: a single row dated
-- 9 December 2025 carries loc_id = 7, and mine_face has no face 7 -- the face
-- list was built from the PLAN's rows, and the day-wise table has a number
-- the plan never carried.
--
-- That row is 45 MT across 3 trips. It is real production and it is not
-- getting deleted to make a constraint pass, and inventing a face record to
-- name a place nobody can name would be worse: a master row that exists only
-- to satisfy a check is a lie the next person has to discover.
--
-- So the key goes on NOT VALID. New and updated rows are checked from now on;
-- the one row we cannot explain is left alone and stays visible. NOT VALID
-- also means no full-table verification scan, so the ACCESS EXCLUSIVE lock is
-- held for a moment rather than for the length of a read.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ── the column, on both tables ─────────────────────────────────────────────
ALTER TABLE excavation_plan
  ADD COLUMN IF NOT EXISTS location_id bigint;
ALTER TABLE day_wise_excavation
  ADD COLUMN IF NOT EXISTS location_id bigint;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conname = 'excavation_plan_location_fkey') THEN
    ALTER TABLE excavation_plan
      ADD CONSTRAINT excavation_plan_location_fkey
      FOREIGN KEY (location_id) REFERENCES location(location_id);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conname = 'day_wise_excavation_location_fkey') THEN
    ALTER TABLE day_wise_excavation
      ADD CONSTRAINT day_wise_excavation_location_fkey
      FOREIGN KEY (location_id) REFERENCES location(location_id);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_excavation_plan_location
    ON excavation_plan (location_id) WHERE location_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_day_wise_excavation_location
    ON day_wise_excavation (location_id) WHERE location_id IS NOT NULL;


-- ── the key day_wise_excavation never had ──────────────────────────────────
-- NOT VALID: see the header. The 2025-12-09 row stays; nothing new may join
-- it.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conname = 'day_wise_excavation_face_fkey') THEN
    ALTER TABLE day_wise_excavation
      ADD CONSTRAINT day_wise_excavation_face_fkey
      FOREIGN KEY (loc_id) REFERENCES mine_face(face_no) NOT VALID;
  END IF;
END $$;


-- ── the one definition of what location_id means ───────────────────────────
CREATE OR REPLACE FUNCTION minehub.excavation_location_from_face()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  -- Only a CONFIRMED link counts. A link somebody is still thinking about is
  -- not an answer, and a row filled from one would have to be found and
  -- unfilled if they decided otherwise.
  SELECT s.location_id INTO NEW.location_id
    FROM minehub.location_source_link s
   WHERE s.source_table = 'mine_face'
     AND s.source_id    = NEW.loc_id
     AND s.status       = 'CONFIRMED';
  RETURN NEW;
END $$;

COMMENT ON FUNCTION minehub.excavation_location_from_face() IS
  'Fills location_id from the face number, via location_source_link. '
  'NULL means the mine has not yet said which place this face is -- not '
  'that the row has no location.';

DROP TRIGGER IF EXISTS trg_excavation_plan_location ON excavation_plan;
CREATE TRIGGER trg_excavation_plan_location
  BEFORE INSERT OR UPDATE OF loc_id ON excavation_plan
  FOR EACH ROW EXECUTE FUNCTION minehub.excavation_location_from_face();

DROP TRIGGER IF EXISTS trg_day_wise_excavation_location ON day_wise_excavation;
CREATE TRIGGER trg_day_wise_excavation_location
  BEFORE INSERT OR UPDATE OF loc_id ON day_wise_excavation
  FOR EACH ROW EXECUTE FUNCTION minehub.excavation_location_from_face();


-- ── what is already filed ──────────────────────────────────────────────────
-- Only the faces placed so far, which today is two. The rest stay NULL until
-- the mine places them.
UPDATE excavation_plan e
   SET location_id = s.location_id
  FROM minehub.location_source_link s
 WHERE s.source_table = 'mine_face'
   AND s.status       = 'CONFIRMED'
   AND s.source_id    = e.loc_id
   AND e.location_id IS DISTINCT FROM s.location_id;

UPDATE day_wise_excavation w
   SET location_id = s.location_id
  FROM minehub.location_source_link s
 WHERE s.source_table = 'mine_face'
   AND s.status       = 'CONFIRMED'
   AND s.source_id    = w.loc_id
   AND w.location_id IS DISTINCT FROM s.location_id;


COMMENT ON COLUMN excavation_plan.location_id IS
  'The place on the Location Master, where the mine has said which place this '
  'face is. NULL until then. loc_id remains the face number every reader uses.';
COMMENT ON COLUMN day_wise_excavation.location_id IS
  'The place on the Location Master, where the mine has said which place this '
  'face is. NULL until then. loc_id remains the face number every reader uses.';
