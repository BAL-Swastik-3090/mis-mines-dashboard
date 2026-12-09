-- 142: the mine has one list of places, and the other two point at it.
--
-- ╔═══════════════════════════════════════════════════════════════════════╗
-- ║  SUPERSEDED BY 151. DO NOT APPLY.                                     ║
-- ╚═══════════════════════════════════════════════════════════════════════╝
--
-- This file was written, rehearsed and never applied. Migration 151 (applied
-- 9 December 2026) does the same job by a different route, and the two must
-- not both exist: 142 puts the mapping in a column ON mine_face and
-- mines_rom_location, while 151 puts it in location_source_link. Applied
-- together, one face would carry two mappings with nothing saying which is
-- right -- which is the duplication this whole exercise exists to remove,
-- reproduced in the fix for it.
--
-- 151 is the one that stands, because it is applied, because the Location
-- Master screen is built on it, because it handles both older masters with
-- one mechanism, and because it carries location_alias -- the wordings -- for
-- which this file has no equivalent.
--
-- AND ITS PROPOSED MAPPING IS NOW KNOWN TO BE WRONG IN TWO PLACES. The mine
-- has since confirmed that the faces "Pit Bottom East" and "Pit Bottom West"
-- are PIT-EAST and PIT-WEST. This file proposes both of them to PIT-BOTTOM,
-- on the reasonable-looking evidence of their own spelling. That is exactly
-- the failure its own header warns about -- a mapping read off the dominant
-- spelling is a question, not an answer -- and it is why the answer had to
-- come from the mine rather than from the text.
--
-- Kept rather than deleted: the analysis in the header below is the clearest
-- statement anywhere of how the three lists came to exist, and 151's design
-- was argued against it.
--
-- ── THREE LISTS OF THE SAME PIT ─────────────────────────────────────────────
-- minehub carries three overlapping registers of where work happens:
--
--   location            27 rows, the platform master. TWENTY-SIX tables carry
--                       a foreign key to it -- asset, shift_plan, shift_
--                       instance, deployment, trip (source and destination),
--                       weighbridge, event and its ten partitions, hoto,
--                       hoto_device, hoto_session, operator, face_plan,
--                       mines_hourly_point, shift_calendar, event_default.
--                       Built by migrations 001, 056, 060 and 066.
--
--   mine_face           17 rows, reachable only from excavation_plan. Its
--                       names were DERIVED from the plan's own free text by
--                       migration 130, because that text was the only
--                       description a face had.
--
--   mines_rom_location   5 rows, reachable only from the ROM entry. Migration
--                       132 made it, and one of its rows still carries the
--                       note "Awaiting the mine's word on whether this is BAL
--                       West."
--
-- So "North West" is a row in all three, with three ids and no statement
-- anywhere that they are the same place. Any question that crosses modules --
-- what did the North West face excavate, and which tippers were deployed
-- there, and what did the weighbridge take off it -- cannot be answered by
-- joining, because there is nothing to join on.
--
-- ── WHY THIS DOES NOT CREATE A FOURTH LIST ──────────────────────────────────
-- The obvious move is a new, clean master. That is how there came to be three.
-- location already IS the master: it is the one the rest of the platform
-- commits to, it carries the hierarchy (a pit's faces hang off the pit), and
-- it is the only one of the three that was typed rather than inferred. So the
-- other two gain a pointer to it and keep their own identity and history.
--
-- NOTHING IS RE-POINTED AND NOTHING IS DELETED. excavation_plan.loc_id still
-- names a face, mines_rom_entry still names a ROM location, and every stored
-- row reads exactly as it did. This migration only adds the sentence that was
-- missing: which place in the master each of them is.
--
-- ── THE MAPPING IS PROPOSED, NOT DECIDED ────────────────────────────────────
-- Migration 130 warned about precisely this join: "minehub.location cannot
-- stand in for it either: its ids are a different series (its 4 is PIT-EAST,
-- the plan's 4 is Pit Bottom West), so joining the two would silently
-- mislabel every face." That warning stands. The mapping below is read off
-- the spelling the mine itself used most often against each face, and it is
-- written as PROPOSED. The Faces screen shows it, and somebody at the mine
-- confirms or corrects it. Until they do, nothing reports across the two
-- lists -- a proposed mapping is a question, not an answer.
--
-- The evidence for each is the dominant spelling and its count, in the
-- comment beside it. Where the evidence is thin the row is left unmapped
-- rather than guessed.
--
-- ── WHAT THIS SETTLES ABOUT THE TWO DUPLICATE PAIRS ─────────────────────────
-- Faces 5 and 10 are both "South ob"; 11 and 13 are both "West ore". 130
-- appended the face number to the name to keep them apart and asked the mine
-- which was which. With a location each, the question becomes answerable
-- rather than cosmetic: both of 5 and 10 propose to PIT-SOUTH and both of 11
-- and 13 to PIT-WEST, which says they are two faces in one pit and not two
-- names for one face. The mine still confirms it; the difference is that they
-- are now confirming a statement instead of inventing one.

SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ---------------------------------------------------------------------------
-- 1. A FACE BELONGS TO A PLACE
-- ---------------------------------------------------------------------------
ALTER TABLE mine_face
    ADD COLUMN IF NOT EXISTS location_id bigint;

-- UNSET IS THE DEFAULT, AND IT IS NOT 'NONE'.
-- The first draft of this migration defaulted the column to 'PROPOSED' and
-- added the settled-check in this same block, before section 2 had proposed
-- anything -- so seventeen rows sat at PROPOSED with a NULL location and the
-- ALTER was refused by its own constraint. The rehearsal caught it.
--
-- The fix is not to reorder it and move on: the refusal was pointing at a
-- missing state. "Nobody has looked at this yet" and "a person looked and
-- says this face is not in the master" are different facts, and only the
-- second is NONE. Four states, and the settled-check is added at the end of
-- section 2, once the proposals exist.
ALTER TABLE mine_face
    ADD COLUMN IF NOT EXISTS location_match varchar(10) NOT NULL DEFAULT 'UNSET';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'mine_face_location_fkey') THEN
        ALTER TABLE mine_face
            ADD CONSTRAINT mine_face_location_fkey
            FOREIGN KEY (location_id) REFERENCES location (location_id)
            ON UPDATE CASCADE ON DELETE SET NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'mine_face_location_match_check') THEN
        ALTER TABLE mine_face
            ADD CONSTRAINT mine_face_location_match_check
            CHECK (location_match IN ('UNSET', 'PROPOSED', 'CONFIRMED', 'NONE'));
    END IF;
END $$;

COMMENT ON COLUMN mine_face.location_id IS
  'Which place in minehub.location this face is part of. The master the rest '
  'of the platform uses -- asset, trip, weighbridge, shift_plan and twenty-'
  'two others. NULL until somebody says.';

COMMENT ON COLUMN mine_face.location_match IS
  'UNSET: nobody has looked. PROPOSED: read off the spelling the mine used '
  'most, by migration 142, and not yet checked by anybody. CONFIRMED: a '
  'person at the mine said so. NONE: a person looked and says this face is '
  'not in the master. Nothing reports across the two lists on anything but '
  'CONFIRMED.';

CREATE INDEX IF NOT EXISTS mine_face_location_idx
    ON mine_face (location_id) WHERE location_id IS NOT NULL;


-- ---------------------------------------------------------------------------
-- 2. THE PROPOSED MAPPING
-- ---------------------------------------------------------------------------
-- Face by face, to the location CODE rather than its id, because the ids are
-- the very thing 130 warned are a different series. A code that does not
-- exist maps to nothing and is reported by the check at the end rather than
-- silently skipped.
WITH proposed(face_no, loc_code, evidence) AS (VALUES
    -- Pit faces, named for the pit they are cut into.
    ( 1, 'PIT-EAST',        'East ore&ob, 476 rows Feb-Aug 2026'),
    ( 2, 'PIT-BOTTOM',      'Pit Bottom East x188, PBE ore x100'),
    ( 3, 'PIT-WEST',        'West ore&ob, 603 rows, 17 spellings'),
    ( 4, 'PIT-BOTTOM',      'Pit Bottom West x153, PBW ore x47'),
    ( 5, 'PIT-SOUTH',       'South ob, OB only, stopped 14-03-2026'),
    ( 6, 'PIT-BOTTOM',      'PBW ore, 85 rows, Jan 2026 only'),
    ( 8, 'PIT-NORTH',       'North ob x616, North OB x90'),
    ( 9, 'PIT-EAST',        'East ob, 96 rows to 16-05-2026'),
    (10, 'PIT-SOUTH',       'South ob, ore as well, ran to 31-05-2026'),
    (11, 'PIT-WEST',        'West ore, 89 rows, Jan 2026 only'),
    (12, 'PIT-NORTH',       'North Bench OB 13 to 31 MRL, 3 rows'),
    (13, 'PIT-WEST',        'West ore, 1 row, 16-01-2026'),
    (15, 'PIT-BOTTOM',      'PB ore, 106 rows Jan-Aug 2026'),
    (24, 'PIT-SOUTH-WEST',  'South West Ore x153, SW ore&ob x91'),
    (25, 'PIT-NORTH-WEST',  'North West OB, 183 rows, one spelling only'),
    (26, 'PIT-NORTH-EAST',  'NE ob x160, North East OB x93'),
    -- Not a pit at all: the LG dump, which the stack yard location covers.
    (30, 'STACK-LG-ETP',    'LG Dump Ore x153, Lg Dump2 x52')
)
UPDATE mine_face f
   SET location_id    = l.location_id,
       location_match = 'PROPOSED',
       note = COALESCE(f.note || ' ', '')
              || 'Proposed to ' || l.code || ' by migration 142 on the '
              || 'evidence: ' || p.evidence || '. Not yet confirmed.'
  FROM proposed p
  JOIN location l ON l.code = p.loc_code
 WHERE f.face_no = p.face_no
   AND f.location_id IS NULL;

-- NOW the settled-check can go on, because the proposals exist. A mapping
-- cannot be PROPOSED or CONFIRMED against nothing; UNSET and NONE both carry
-- a NULL location and mean different things.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'mine_face_location_settled_check') THEN
        ALTER TABLE mine_face
            ADD CONSTRAINT mine_face_location_settled_check
            CHECK (location_match IN ('UNSET', 'NONE')
                   OR location_id IS NOT NULL);
    END IF;
END $$;


-- ---------------------------------------------------------------------------
-- 3. A ROM LOCATION BELONGS TO A PLACE TOO
-- ---------------------------------------------------------------------------
ALTER TABLE mines_rom_location
    ADD COLUMN IF NOT EXISTS pit_location_id bigint;

ALTER TABLE mines_rom_location
    ADD COLUMN IF NOT EXISTS location_match varchar(10) NOT NULL DEFAULT 'UNSET';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'mines_rom_location_location_fkey') THEN
        ALTER TABLE mines_rom_location
            ADD CONSTRAINT mines_rom_location_location_fkey
            FOREIGN KEY (pit_location_id) REFERENCES location (location_id)
            ON UPDATE CASCADE ON DELETE SET NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'mines_rom_location_match_check') THEN
        ALTER TABLE mines_rom_location
            ADD CONSTRAINT mines_rom_location_match_check
            CHECK (location_match IN ('UNSET', 'PROPOSED', 'CONFIRMED', 'NONE'));
    END IF;
END $$;

COMMENT ON COLUMN mines_rom_location.pit_location_id IS
  'Which place in minehub.location this ROM location is. Named pit_location_id '
  'and not location_id because this table already has a location_id of its '
  'own, which is its own key -- the collision is exactly why this column had '
  'to be added rather than the two tables simply joined.';

-- The ROM list is five rows and its names are closer to the master's than the
-- faces' are. Matched on the master's own name, case-folded, and nothing
-- else: a ROM location whose name is not in the master is left for a person.
UPDATE mines_rom_location r
   SET pit_location_id = l.location_id,
       location_match  = 'PROPOSED',
       note = COALESCE(r.note || ' ', '')
              || 'Proposed to ' || l.code || ' by migration 142 on an exact '
              || 'name match. Not yet confirmed.'
  FROM location l
 WHERE lower(btrim(r.name)) = lower(btrim(l.name))
   AND l.location_type = 'PIT'
   AND r.pit_location_id IS NULL;


-- ---------------------------------------------------------------------------
-- 4. SAY WHAT LANDED
-- ---------------------------------------------------------------------------
-- A migration that silently maps nothing looks exactly like one that worked.
DO $$
DECLARE
    faces_total   int;
    faces_mapped  int;
    rom_total     int;
    rom_mapped    int;
BEGIN
    SELECT count(*), count(location_id) INTO faces_total, faces_mapped
      FROM mine_face;
    SELECT count(*), count(pit_location_id) INTO rom_total, rom_mapped
      FROM mines_rom_location;

    RAISE NOTICE 'mine_face: % of % faces proposed to a location',
                 faces_mapped, faces_total;
    RAISE NOTICE 'mines_rom_location: % of % proposed to a location',
                 rom_mapped, rom_total;

    IF faces_mapped = 0 THEN
        RAISE EXCEPTION 'Not one face mapped. The location codes this '
                        'migration names are not in minehub.location, so the '
                        'mapping would have been silently empty.';
    END IF;
END $$;
