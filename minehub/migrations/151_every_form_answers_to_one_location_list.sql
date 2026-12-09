-- 151 · Every form answers to one location list
-- ===========================================================================
--
-- PHASE 1 of making minehub.location the mine's single location master.
-- Nothing is repointed here. No form changes where it writes. This migration
-- only builds the master's missing parts and records what is already known,
-- so that Phase 2 can move one form at a time onto it with a map to follow.
--
-- ── WHY THIS IS NEEDED: THERE ARE THREE MASTERS, NOT ONE ───────────────────
-- A place in this mine is currently recorded in up to three tables at once:
--
--   mine_face           17 rows   excavation_plan (4,554), day_wise (2,319)
--   mines_rom_location   5 rows   mines_rom_entry (79), rom_stack_line (418)
--   location            27 rows   26 tables FK into it -- HOTO, deployment,
--                                 shift, trip, weighbridge, event, asset,
--                                 operator, face_plan, hourly points
--
-- The same ground therefore has several records. Measured, not guessed:
--
--   Pit Bottom West  = mine_face #4
--                    + mines_rom_location #1  'West Pit Bottom'  (39+39 rows)
--                    + mines_rom_location #15 'West Pit'         (0 rows)
--                    + location #7            'West' (PIT)
--   Pit Bottom East  = mine_face #2
--                    + mines_rom_location #13 'East Pit Bottom'  (34 rows)
--                    + location #4            'East' (PIT)
--   South West       = mine_face #24 + mines_rom_location #7 + location #30
--
-- mines_rom_location has no uniqueness rule of any kind, which is how
-- 'West Pit Bottom', 'West Pit' and 'West' came to sit beside one another --
-- the last of them carrying a note, written on 21 November 2026, that reads
-- "Awaiting the mine's word on whether this is BAL West". Somebody met this
-- problem already and had nowhere to put the answer.
--
-- ── WHY location WINS ───────────────────────────────────────────────────────
-- Not because it is the biggest -- it is the middle one. Because:
--   * 26 tables already hold a foreign key into it. Migrating TO it moves
--     7,370 rows; migrating AWAY from it would move everything else.
--   * It is typed and hierarchical. The mine's shift-wise form works in pit
--     zones, dumps, plant, gate and workshop, and location_type already names
--     all of them -- FACE and BENCH included. mine_face cannot express any of
--     it: a Gabion Wall is not a mining face and has no ORE/OB yield.
--   * It already carries rl_metres, which is the faces' bench RL, and status,
--     which is their working / not worked.
--
-- ── THE TRAP THIS MIGRATION EXISTS TO DISARM ────────────────────────────────
-- face_no and location_id are BOTH small integers starting at 1, and they
-- mean different places:
--
--      id    mine_face                      location
--      4     Pit Bottom West                East (PIT)
--      5     South ob                       North (PIT)
--      8     North ob                       MRL (STOCKPILE)
--      12    North Bench OB 13 to 31 MRL    West (PIT)
--
-- So excavation_plan.loc_id can NEVER be copied into a location_id column.
-- Any Phase 2 repoint must go through location_source_link below, row by
-- row. A straight copy would pass every test and silently file one face's
-- tonnage against another's ground.
--
-- ── WHAT IS DELIBERATELY NOT DONE HERE ──────────────────────────────────────
-- No merging. Only the two links the mine has confirmed are written. The
-- other fifteen faces and three ROM locations stay unlinked and are shown on
-- the master screen as "not yet placed", with a suggestion beside each, for a
-- person to confirm -- the same suggest-never-decide rule that migration 148
-- established for spellings, and for the same reason: 'Pit Bottom East' and
-- 'Pit Bottom West' are 93.3% similar and are two different places.
--
-- Locations #10 'Ore Plot / Stack Yard' and #31 'Stack Yard / LG Dump / ETP'
-- each name several places in one row and ought to be split. They are left
-- alone: other tables reference them, and splitting a record something points
-- at is a Phase 2 action with its own verification, not a seed.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ── the master grows the two things a face needs ───────────────────────────
-- A FACE is a location like any other; it just answers one extra question --
-- what it yields. Kept on the master rather than in a side table so that one
-- row is the whole truth about a place, and a screen listing locations does
-- not have to join to find out whether one of them is a face.
ALTER TABLE location ADD COLUMN IF NOT EXISTS face_kind text;
ALTER TABLE location DROP CONSTRAINT IF EXISTS location_face_kind_check;
ALTER TABLE location ADD CONSTRAINT location_face_kind_check
    CHECK (face_kind IS NULL OR face_kind IN ('ORE', 'OB', 'ORE_OB'));

COMMENT ON COLUMN location.face_kind IS
  'What this place yields, for the places that are worked: ORE, OB or both. '
  'NULL for everything that is not a working face -- a gate, a dump, the '
  'weighbridge. Carried over from mine_face.face_kind.';

-- mine_face has had a note since it was built, and it is the column that
-- holds "awaiting the mine's word". The master needs one for the same reason.
ALTER TABLE location ADD COLUMN IF NOT EXISTS note text;

COMMENT ON COLUMN location.note IS
  'Free text about this place -- most usefully, what is still unsettled '
  'about it. mines_rom_location #12 carried exactly such a note for three '
  'weeks with nowhere to resolve it.';

-- The shift-wise form works at a View Point and a Gabion Wall. Neither is a
-- pit, a plant or a road, and inventing one of those for them would put a
-- wrong word in the master to avoid widening a list.
ALTER TABLE location DROP CONSTRAINT IF EXISTS location_location_type_check;
ALTER TABLE location ADD CONSTRAINT location_location_type_check
    CHECK (location_type IN
      ('SITE', 'PIT', 'BENCH', 'FACE', 'STOCKYARD', 'STOCKPILE', 'ROM',
       'PLANT', 'GATE', 'WEIGHBRIDGE', 'WORKSHOP', 'FUEL_POINT', 'DUMP',
       'SUMP', 'ROAD', 'OTHER'));


-- ── the other words that mean a location ───────────────────────────────────
-- migration 148's mine_face_alias, widened from one form to all of them.
-- That table stays where it is and keeps serving the excavation upload until
-- Phase 2 moves it; this one is the master's own, and it is what stops a
-- second record for a place that already exists.
CREATE TABLE IF NOT EXISTS location_alias (

    -- The normalised spelling. PRIMARY KEY, so one wording can never mean
    -- two places -- across every form, not just within one.
    alias_norm   varchar(80) PRIMARY KEY
                 CHECK (btrim(alias_norm) <> ''),

    -- What somebody actually typed, the first time it was agreed.
    alias_text   varchar(80) NOT NULL
                 CHECK (btrim(alias_text) <> ''),

    location_id  bigint      NOT NULL
                 REFERENCES location (location_id) ON DELETE CASCADE,

    -- CONFIRMED: a person chose this place for this wording.
    -- SEEDED:    written by a migration from what the mine supplied or what
    --            filed rows prove, and never reviewed.
    origin       varchar(10) NOT NULL DEFAULT 'CONFIRMED'
                 CHECK (origin IN ('CONFIRMED', 'SEEDED')),

    -- Which form first used this wording. A label for people reading the
    -- list, not a key: an alias means the same place whoever typed it.
    first_seen_in varchar(40),

    entry_id     varchar(32) NOT NULL,
    entry_date   timestamptz NOT NULL DEFAULT now(),
    updated_by   varchar(32),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE location_alias IS
  'Every wording any form has used for a place, resolving to one location. '
  'One row per normalised wording, so a spelling can never mean two places. '
  'This is the mechanism that keeps duplicates out: a wording already here '
  'resolves silently, and one that is not is shown to a person before any '
  'location is created.';

COMMENT ON COLUMN location_alias.alias_norm IS
  'Lower case, & as and, punctuation to single spaces, trimmed. Computed in '
  'Python by services/mine_face_resolve.py, NOT by the database -- one copy '
  'of the rule, so it cannot drift.';

CREATE INDEX IF NOT EXISTS idx_location_alias_location
    ON location_alias (location_id);


-- ── which record in an older master IS which location ──────────────────────
-- The map Phase 2 follows. Until a source record appears here, nothing about
-- it has been decided, and the master screen lists it as not yet placed.
--
-- PRIMARY KEY (source_table, source_id): one face is one location. Several
-- source records MAY point at the same location -- that is exactly what a
-- confirmed merge is, and it is how 'West Pit Bottom', 'West Pit' and the
-- face called 'Pit Bottom West' will end up as one place.
CREATE TABLE IF NOT EXISTS location_source_link (

    source_table varchar(40) NOT NULL
                 CHECK (source_table IN ('mine_face', 'mines_rom_location')),
    source_id    integer     NOT NULL,

    location_id  bigint      NOT NULL
                 REFERENCES location (location_id) ON DELETE CASCADE,

    -- CONFIRMED: somebody at the mine said these are the same ground.
    -- PROPOSED:  a suggestion recorded for review. NOTHING may be repointed
    --            on a PROPOSED row -- Phase 2 reads CONFIRMED only.
    status       varchar(10) NOT NULL DEFAULT 'CONFIRMED'
                 CHECK (status IN ('CONFIRMED', 'PROPOSED')),

    note         text,
    entry_id     varchar(32) NOT NULL,
    entry_date   timestamptz NOT NULL DEFAULT now(),
    updated_by   varchar(32),
    updated_at   timestamptz NOT NULL DEFAULT now(),

    PRIMARY KEY (source_table, source_id)
);

COMMENT ON TABLE location_source_link IS
  'Says that a row in mine_face or mines_rom_location is the same ground as '
  'a row in location. The map every Phase 2 repoint must go through, because '
  'face_no and location_id are both small integers that mean different '
  'places -- face 4 is Pit Bottom West, location 4 is East.';

CREATE INDEX IF NOT EXISTS idx_location_source_link_location
    ON location_source_link (location_id);


-- ── the places the shift-wise form works that the master had not heard of ──
-- Supplied by the mine, 9 December 2026. Fourteen of its twenty names already
-- existed in location and need only an alias, below. These five did not.
--
-- Gabion Wall and View Point are OTHER on purpose: the mine has not yet said
-- whether they are places plant parks or places it works, and OTHER is an
-- honest "not yet classified" where PIT or ROAD would be a guess written into
-- the master as though it were known.
INSERT INTO location (code, name, location_type, parent_id, status, note, created_by)
SELECT v.code, v.name, v.ltype,
       (SELECT location_id FROM location WHERE code = 'KALIAPANI'),
       'ACTIVE', v.note, 'migration-151'
  FROM (VALUES
    ('WEIGHBRIDGE-1', 'Near Weighbridge-1', 'WEIGHBRIDGE',
     'From the mine''s shift-wise location list. Confirm whether this is the '
     'same place as the weighbridge the weighbridge table records against.'),
    ('GABION-WALL',   'Gabion Wall',        'OTHER',
     'From the mine''s shift-wise location list. Type not yet settled.'),
    ('VIEW-POINT',    'View Point',         'OTHER',
     'From the mine''s shift-wise location list. Type not yet settled.'),
    ('ETP',           'ETP Side',           'PLANT',
     'From the mine''s shift-wise location list. Location #31 also names ETP '
     'inside "Stack Yard / LG Dump / ETP"; that row should be split in '
     'Phase 2 and its ETP rows pointed here.'),
    ('GARAGE',        'Garage Side',        'WORKSHOP',
     'From the mine''s shift-wise location list.')
  ) AS v(code, name, ltype, note)
 WHERE NOT EXISTS (SELECT 1 FROM location l WHERE l.code = v.code);


-- ── the two merges the mine has confirmed ──────────────────────────────────
-- Confirmed 9 December 2026: the PIT zones called East and West are the same
-- ground as the faces called Pit Bottom East and Pit Bottom West. Everything
-- else stays unlinked until somebody says so.
INSERT INTO location_source_link
       (source_table, source_id, location_id, status, note, entry_id)
SELECT 'mine_face', v.face_no,
       (SELECT location_id FROM location WHERE code = v.code),
       'CONFIRMED', v.note, 'migration-151'
  FROM (VALUES
    (2, 'PIT-EAST', 'Face "Pit Bottom East" is PIT East. Confirmed by the mine.'),
    (4, 'PIT-WEST', 'Face "Pit Bottom West" is PIT West. Confirmed by the mine.')
  ) AS v(face_no, code, note)
 WHERE EXISTS (SELECT 1 FROM mine_face f WHERE f.face_no = v.face_no)
ON CONFLICT (source_table, source_id) DO NOTHING;


-- ── the mine's twenty shift-wise wordings, each resolving to one place ─────
-- SEEDED, not CONFIRMED: the mine gave the list of names, not a statement
-- that each equals the master row matched here. Fourteen are plain matches of
-- an existing row; the other six are the rows created above, where the
-- wording IS the name.
INSERT INTO location_alias
       (alias_norm, alias_text, location_id, origin, first_seen_in, entry_id)
SELECT v.norm, v.txt,
       (SELECT location_id FROM location WHERE code = v.code),
       'SEEDED', 'shift-wise form', 'migration-151'
  FROM (VALUES
    ('out side',           'Out Side',           'OUTSIDE'),
    ('near weighbridge 1', 'Near Weighbridge-1', 'WEIGHBRIDGE-1'),
    ('cobp',               'COBP',               'COB'),
    ('gabion wall',        'Gabion Wall',        'GABION-WALL'),
    ('view point',         'View Point',         'VIEW-POINT'),
    ('etp side',           'ETP Side',           'ETP'),
    ('ore plot',           'ORE Plot',           'STACK-YARD'),
    ('dump 1',             'Dump-1',             'DUMP-1'),
    ('dump 2',             'Dump-2',             'DUMP-2'),
    ('dump 3',             'Dump-3',             'DUMP-3'),
    ('north east',         'North East',         'PIT-NORTH-EAST'),
    ('north west',         'North West',         'PIT-NORTH-WEST'),
    ('north side',         'North Side',         'PIT-NORTH'),
    ('south side',         'South Side',         'PIT-SOUTH'),
    ('south east',         'South East',         'PIT-SOUTH-EAST'),
    ('south west',         'South West',         'PIT-SOUTH-WEST'),
    ('pit bottom',         'Pit Bottom',         'PIT-BOTTOM'),
    ('pit bottom east',    'Pit Bottom East',    'PIT-EAST'),
    ('pit bottom west',    'Pit Bottom West',    'PIT-WEST'),
    ('garage side',        'Garage Side',        'GARAGE')
  ) AS v(norm, txt, code)
 WHERE EXISTS (SELECT 1 FROM location l WHERE l.code = v.code)
ON CONFLICT (alias_norm) DO NOTHING;


-- ── permissions ────────────────────────────────────────────────────────────
-- Migration 095 is the statement of what mines_app may touch. The master
-- screen reads and writes both new tables, and writes location itself when
-- somebody adds a place.
GRANT SELECT, INSERT, UPDATE, DELETE ON location_alias       TO mines_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON location_source_link TO mines_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON location             TO mines_app;
