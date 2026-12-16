-- 220: Enter Hourly Production -- the mine's revised location list and order.
--
-- 1. Two new places, South Top and North Top.
-- 2. ETP Side, Dump-1, Dump-2 and Dump-3 become additional locations.
-- 3. The main locations in the order the mine reads them:
--      COBP, ORE Plot, Pit Bottom, Pit Bottom East, Pit Bottom West,
--      North Top, North East, North West, North Side,
--      South Top, South East, South West, South Side,
--      Garage Side, Middle Bund.
-- 4. The old sheet's three "NORTH TOP ..." / "SOUTH TOP ..." columns were
--    filed under North and South because the Tops were not in the portal's
--    list. They move to the Tops, so the form reuses them for North/South
--    Top and no longer offers one for South Side. Their trips stay on them;
--    the Hourly Production MIS reads trips by material, not by location, so
--    no figure changes.
--
-- The form reads its list from mines_hourly_grid_location (migration 205);
-- nothing in the code names a location. Safe to run twice.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

INSERT INTO location (code, name, location_type, parent_id, status, sort_order, created_by, note)
SELECT v.code, v.name, 'PIT', s.location_id, 'ACTIVE', v.sort_order, 'migration-220',
       'From the mine''s revised hourly production location list (Dec 2026).'
  FROM (VALUES
      ('PIT-SOUTH-TOP', 'South Top', 12),
      ('PIT-NORTH-TOP', 'North Top', 42)
  ) AS v(code, name, sort_order)
  JOIN location s ON s.code = 'KALIAPANI'
ON CONFLICT (code) DO NOTHING;

INSERT INTO mines_hourly_grid_location (location_id, label, is_additional, sort_order, updated_by)
SELECT l.location_id, v.label, v.is_additional, v.sort_order, 'migration-220'
  FROM (VALUES
      ('COB',             'COBP',            FALSE,  10),
      ('STACK-YARD',      'ORE Plot',        FALSE,  20),
      ('PIT-BOTTOM',      'Pit Bottom',      FALSE,  30),
      ('PIT-BOTTOM-EAST', 'Pit Bottom East', FALSE,  40),
      ('PIT-BOTTOM-WEST', 'Pit Bottom West', FALSE,  50),
      ('PIT-NORTH-TOP',   'North Top',       FALSE,  60),
      ('PIT-NORTH-EAST',  'North East',      FALSE,  70),
      ('PIT-NORTH-WEST',  'North West',      FALSE,  80),
      ('PIT-NORTH',       'North Side',      FALSE,  90),
      ('PIT-SOUTH-TOP',   'South Top',       FALSE, 100),
      ('PIT-SOUTH-EAST',  'South East',      FALSE, 110),
      ('PIT-SOUTH-WEST',  'South West',      FALSE, 120),
      ('PIT-SOUTH',       'South Side',      FALSE, 130),
      ('GARAGE',          'Garage Side',     FALSE, 140),
      ('MIDDLE-BUND',     'Middle Bund',     FALSE, 150),
      ('ETP',             'ETP Side',        TRUE,  240),
      ('DUMP-1',          'Dump-1',          TRUE,  250),
      ('DUMP-2',          'Dump-2',          TRUE,  260),
      ('DUMP-3',          'Dump-3',          TRUE,  270)
  ) AS v(code, label, is_additional, sort_order)
  JOIN location l ON l.code = v.code
ON CONFLICT (location_id) DO UPDATE
   SET is_additional = EXCLUDED.is_additional, sort_order = EXCLUDED.sort_order,
       updated_at = now(), updated_by = EXCLUDED.updated_by;

UPDATE mines_hourly_point p
   SET location_id = new.location_id, updated_at = now(), updated_by = 'migration-220'
  FROM (VALUES ('NORTH TOP %', 'PIT-NORTH', 'PIT-NORTH-TOP'),
               ('SOUTH TOP %', 'PIT-SOUTH', 'PIT-SOUTH-TOP')) AS v(named, was, now_at)
  JOIN location old ON old.code = v.was
  JOIN location new ON new.code = v.now_at
 WHERE p.label LIKE v.named AND p.location_id = old.location_id;
