-- 205 · Hourly production: fixed locations, four materials
-- ===========================================================================
--
-- The mine has fixed where hourly trips are reported from. Every location
-- can send any of four materials at any hour -- ORE, OB, SILT, LG -- so the
-- Enter Hourly Production form becomes one day grid per material: hours
-- down, the fixed locations across, an optional mRL under each location.
--
-- ── TWO LISTS, BOTH DATA ───────────────────────────────────────────────────
--   mines_hourly_grid_location  which portal locations the form shows, under
--                               the name the mine uses, in its order; the
--                               "additional" ones are folded away on screen.
--   mines_hourly_grid_material  the materials the form takes, each mapped to
--                               the portal's material_category (and material,
--                               where one category holds two -- ORE and LG).
--
-- A location or material added later is an INSERT here; one dropped is
-- is_active = FALSE. Nothing in the code lists either.
--
-- Trips are still stored as before -- mines_hourly_trip against a
-- mines_hourly_point -- one point per location x material x mRL, created by
-- the form the first time it is used. So the Hourly Production MIS and every
-- day already filed read exactly as they did.
--
-- ── THREE NEW PLACES ──────────────────────────────────────────────────────
-- Pit Bottom East, Pit Bottom West and Middle Bund were not in the portal's
-- location master. They are added to it here.
--
-- Idempotent. Carries no BEGIN/COMMIT, so it can be rehearsed in a
-- transaction and rolled back.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── the three new locations ───────────────────────────────────────────────
INSERT INTO location (code, name, location_type, parent_id, status, sort_order, created_by, note)
SELECT v.code, v.name, v.location_type, s.location_id, 'ACTIVE', v.sort_order, 'migration-205',
       'From the mine''s fixed hourly production location list (Dec 2026).'
  FROM (VALUES
      ('PIT-BOTTOM-EAST', 'Pit Bottom East', 'PIT',   52),
      ('PIT-BOTTOM-WEST', 'Pit Bottom West', 'PIT',   54),
      ('MIDDLE-BUND',     'Middle Bund',     'OTHER', 100)
  ) AS v(code, name, location_type, sort_order)
  JOIN location s ON s.code = 'KALIAPANI'
ON CONFLICT (code) DO NOTHING;

-- ── the form's locations ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_hourly_grid_location (
    location_id    integer      PRIMARY KEY REFERENCES location (location_id),
    label          varchar(60)  NOT NULL,
    is_additional  boolean      NOT NULL DEFAULT FALSE,
    sort_order     integer      NOT NULL,
    is_active      boolean      NOT NULL DEFAULT TRUE,
    updated_at     timestamptz  NOT NULL DEFAULT now(),
    updated_by     varchar(50),
    CONSTRAINT ck_mines_hourly_grid_location_label CHECK (btrim(label) <> '')
);

INSERT INTO mines_hourly_grid_location (location_id, label, is_additional, sort_order, updated_by)
SELECT l.location_id, v.label, v.is_additional, v.sort_order, 'migration-205'
  FROM (VALUES
      ('COB',             'COBP',               FALSE,  10),
      ('ETP',             'ETP Side',           FALSE,  20),
      ('STACK-YARD',      'ORE Plot',           FALSE,  30),
      ('DUMP-1',          'Dump-1',             FALSE,  40),
      ('DUMP-2',          'Dump-2',             FALSE,  50),
      ('DUMP-3',          'Dump-3',             FALSE,  60),
      ('PIT-NORTH-EAST',  'North East',         FALSE,  70),
      ('PIT-NORTH-WEST',  'North West',         FALSE,  80),
      ('PIT-NORTH',       'North Side',         FALSE,  90),
      ('PIT-SOUTH',       'South Side',         FALSE, 100),
      ('PIT-SOUTH-EAST',  'South East',         FALSE, 110),
      ('PIT-SOUTH-WEST',  'South West',         FALSE, 120),
      ('PIT-BOTTOM',      'Pit Bottom',         FALSE, 130),
      ('PIT-BOTTOM-EAST', 'Pit Bottom East',    FALSE, 140),
      ('PIT-BOTTOM-WEST', 'Pit Bottom West',    FALSE, 150),
      ('GARAGE',          'Garage Side',        FALSE, 160),
      ('MIDDLE-BUND',     'Middle Bund',        FALSE, 170),
      ('OUTSIDE',         'Out Side',           TRUE,  200),
      ('WEIGHBRIDGE-1',   'Near Weighbridge-1', TRUE,  210),
      ('GABION-WALL',     'Gabion Wall',        TRUE,  220),
      ('VIEW-POINT',      'View Point',         TRUE,  230)
  ) AS v(code, label, is_additional, sort_order)
  JOIN location l ON l.code = v.code
ON CONFLICT (location_id) DO NOTHING;

-- ── the form's materials ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_hourly_grid_material (
    code                  varchar(10)  PRIMARY KEY,
    label                 varchar(30)  NOT NULL,
    material_category_id  integer      NOT NULL REFERENCES material_category (material_category_id),
    material_id           integer      REFERENCES material (material_id),
    sort_order            integer      NOT NULL,
    is_active             boolean      NOT NULL DEFAULT TRUE,
    updated_at            timestamptz  NOT NULL DEFAULT now(),
    updated_by            varchar(50),
    CONSTRAINT ck_mines_hourly_grid_material_label CHECK (btrim(label) <> '')
);
-- One material per category/material pair: two codes for the same thing
-- would split one location's trips across two columns.
CREATE UNIQUE INDEX IF NOT EXISTS ux_mines_hourly_grid_material_identity
    ON mines_hourly_grid_material (material_category_id, COALESCE(material_id, 0));

-- ORE is the ore category with no material named; LG is the ore category's
-- LG material, as the sheet's "... LG" columns were. OB is the overburden
-- material, as the sheet's OB columns were. SILT is the silt category.
INSERT INTO mines_hourly_grid_material (code, label, material_category_id, material_id, sort_order, updated_by)
SELECT v.code, v.label, c.material_category_id, m.material_id, v.sort_order, 'migration-205'
  FROM (VALUES
      ('ORE',  'ORE',  'ORE',        NULL,         10),
      ('OB',   'OB',   'OVERBURDEN', 'OVERBURDEN', 20),
      ('SILT', 'SILT', 'SILT',       NULL,         30),
      ('LG',   'LG',   'ORE',        'ORE-LG',     40)
  ) AS v(code, label, cat_code, mat_code, sort_order)
  JOIN material_category c ON c.code = v.cat_code
  LEFT JOIN material m ON m.code = v.mat_code
ON CONFLICT (code) DO NOTHING;

GRANT SELECT, INSERT, UPDATE, DELETE ON mines_hourly_grid_location TO mines_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON mines_hourly_grid_material TO mines_app;
