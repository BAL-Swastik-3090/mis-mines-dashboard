-- 149 · Hourly production: columns the mine renames and adds, kept joinable
-- RENUMBERED 143 -> 149 on 2026-12-05: the developer's branch took 140, 142 and 143
-- for other changes. This file was applied to the shared database under its old
-- number, so rows it wrote there carry 'migration-143'. It is idempotent: running
-- it again changes nothing.
-- ===========================================================================
--
-- The people who fill the sheet rename its columns and open new ones as the
-- pit moves -- November's workbook has "WEST SIDE 80mrl ORE" becoming
-- "WEST Side ORE" and then "WEST Side ORE(80MRL)", and OFFICE TO DUMP,
-- NORTH BOULDER and VIEW POINT OB appearing mid-month. In Excel the heading
-- IS the data, so every rename splits a history. Here a column has:
--
--   a NAME      what the heading says on a day; free to change, kept by day
--               in mines_hourly_point_label, so a report shows the name used
--               that day and a trend runs straight through a rename;
--   an IDENTITY where it is and what it moves: location_id (the portal's
--               location), mrl, material_id / material_category_id. Locked
--               once trips are filed against it -- a change of place or
--               material is a NEW column, never a silent re-meaning of old
--               figures. (A missing part may still be filled in.)
--   an ID       point_id, which every trip is stored against.
--
-- Two columns that turn out to be one place are MERGED: the duplicate's
-- trips move to the other, merged_into points at it, and each moved trip
-- remembers origin_point_id so the merge can be undone.
--
--   mines_hourly_point_label  (point_id, valid_from) -> label. The existing
--                             columns are seeded with valid_from 1900-01-01,
--                             meaning "from the start".
--   mines_hourly_point        + material_id, merged_into, merged_at, merged_by
--   mines_hourly_trip         + origin_point_id
--   permission hourly.manage  review new columns, fix identity, merge, undo;
--                             granted to MANAGEMENT (SUPERADMIN by trigger).
--
-- The 23 columns of 147 get their identity as their names read (area from the
-- portal's location codes, mRL from the name, material where the name says
-- it). Only columns whose identity is still empty are touched.
--
-- The tables altered are the form's own and hold a few dozen rows; the ALTERs
-- are ADD COLUMN without defaults (no rewrite). No COMMIT of its own.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── names by day ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_hourly_point_label (
    point_id    bigint       NOT NULL REFERENCES mines_hourly_point (point_id),
    valid_from  date         NOT NULL,
    label       varchar(120) NOT NULL,
    entry_id    varchar(50)  NOT NULL,
    entry_date  timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (point_id, valid_from),
    CONSTRAINT ck_mines_hourly_point_label_label CHECK (btrim(label) <> '')
);

INSERT INTO mines_hourly_point_label (point_id, valid_from, label, entry_id)
SELECT point_id, DATE '1900-01-01', label, 'migration-149'
  FROM mines_hourly_point
ON CONFLICT DO NOTHING;

-- ── identity and merge on the column ──────────────────────────────────────
ALTER TABLE mines_hourly_point ADD COLUMN IF NOT EXISTS material_id integer REFERENCES material (material_id);
ALTER TABLE mines_hourly_point ADD COLUMN IF NOT EXISTS merged_into bigint  REFERENCES mines_hourly_point (point_id);
ALTER TABLE mines_hourly_point ADD COLUMN IF NOT EXISTS merged_at   timestamptz;
ALTER TABLE mines_hourly_point ADD COLUMN IF NOT EXISTS merged_by   varchar(50);
DO $$ BEGIN
    ALTER TABLE mines_hourly_point
        ADD CONSTRAINT ck_mines_hourly_point_not_self CHECK (merged_into IS NULL OR merged_into <> point_id);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

ALTER TABLE mines_hourly_trip ADD COLUMN IF NOT EXISTS origin_point_id bigint REFERENCES mines_hourly_point (point_id);

-- ── identity of the sheet's 23 columns, as their names read ──────────────
UPDATE mines_hourly_point p
   SET location_id = l.location_id,
       mrl         = COALESCE(p.mrl, v.mrl),
       material_id = m.material_id,
       updated_at  = now(),
       updated_by  = 'migration-149'
  FROM (VALUES
      ('WEST SIDE 80mrl ORE',            'PIT-WEST',       '80', NULL,          NULL),
      ('PIT BOTTOM 35mrl ORE',           'PIT-BOTTOM',     '35', NULL,          NULL),
      ('PIT BOTTOM LG',                  'PIT-BOTTOM',     NULL, 'LG',          'ORE'),
      ('PIT BOTTOM OB',                  'PIT-BOTTOM',     NULL, 'OB',          'OVERBURDEN'),
      ('WEST SIDE SILT',                 'PIT-WEST',       NULL, NULL,          NULL),
      ('WEST SIDE OB',                   'PIT-WEST',       NULL, 'OB',          'OVERBURDEN'),
      ('BOTTOM SILT',                    'PIT-BOTTOM',     NULL, NULL,          NULL),
      ('WEST SIDE LG',                   'PIT-WEST',       NULL, 'LG',          'ORE'),
      ('WEST SIDE Re- Handling Boulder', 'PIT-WEST',       NULL, 'Rehandling',  'REHANDLING'),
      ('COBP Feeding',                   'COB',            NULL, NULL,          NULL),
      ('COBP Tailing',                   'COB',            NULL, 'COB Tailing', 'COB'),
      ('DUMP-2 OB',                      'DUMP-2',         NULL, 'OB',          'OVERBURDEN'),
      ('COBP LUMPS',                     'COB',            NULL, NULL,          NULL),
      ('ETP',                            'STACK-LG-ETP',   NULL, NULL,          NULL),
      ('SOUTH TOP Re-handling boulder',  'PIT-SOUTH',      NULL, 'Rehandling',  'REHANDLING'),
      ('SOUTH TOP SILT Re-handling',     'PIT-SOUTH',      NULL, 'Rehandling',  'REHANDLING'),
      ('SOUTH SIDE OB',                  'PIT-SOUTH',      NULL, 'OB',          'OVERBURDEN'),
      ('(S.WEST) 80MRL OB',              'PIT-SOUTH-WEST', '80', 'OB',          'OVERBURDEN'),
      ('(S.WEST) LG',                    'PIT-SOUTH-WEST', NULL, 'LG',          'ORE'),
      ('NORTH SIDE OB',                  'PIT-NORTH',      NULL, 'OB',          'OVERBURDEN'),
      ('N.WEST OB',                      'PIT-NORTH-WEST', NULL, 'OB',          'OVERBURDEN'),
      ('NORTH TOP OB',                   'PIT-NORTH',      NULL, 'OB',          'OVERBURDEN')
  ) AS v(label, loc_code, mrl, mat_name, mat_cat)
  JOIN location l ON l.code = v.loc_code
  LEFT JOIN material_category mc ON mc.code = v.mat_cat
  LEFT JOIN material m ON m.name = v.mat_name AND m.material_category_id = mc.material_category_id
 WHERE p.label = v.label
   AND p.location_id IS NULL AND p.material_id IS NULL;

-- MAIN HAUL ROAD is not a portal location: only its material.
UPDATE mines_hourly_point p
   SET material_id = m.material_id, updated_at = now(), updated_by = 'migration-149'
  FROM material m JOIN material_category mc USING (material_category_id)
 WHERE p.label = 'MAIN HAUL ROAD OB' AND p.material_id IS NULL
   AND m.name = 'OB' AND mc.code = 'OVERBURDEN';

-- ── the manage permission ─────────────────────────────────────────────────
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES ('hourly.manage', 'Operations', 'Manage the hourly production columns',
        'Review the columns added to the hourly production report, correct '
        'where a column is and what it moves, merge two columns that are one '
        'place, and undo a merge.', FALSE, 516)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-149'
  FROM role r, permission p
 WHERE r.code = 'MANAGEMENT' AND p.code = 'hourly.manage'
ON CONFLICT DO NOTHING;
