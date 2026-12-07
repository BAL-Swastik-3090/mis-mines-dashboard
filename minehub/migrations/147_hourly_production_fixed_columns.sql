-- 147 · The hourly production sheet's columns, as the mine's sheet has them
-- RENUMBERED 141 -> 147 on 2026-12-05: the developer's branch took 140, 142 and 143
-- for other changes. This file was applied to the shared database under its old
-- number, so rows it wrote there carry 'migration-141'. It is idempotent: running
-- it again changes nothing.
-- ===========================================================================
--
-- The columns of the hourly production report are fixed: the mine reports
-- against the same working points every day, in the same order, and the form
-- shows exactly these -- nobody adds, renames or removes one from the screen.
--
-- The 23 visible columns of the mine's November 2026 workbook (sheet "05";
-- the sheet's hidden columns -- S.EAST (BAL) 65 MRL OB/LG and a second
-- N.WEST OB -- are left out, as the mine's own view leaves them out), spelt
-- as the sheet spells them. The material is the portal's material category
-- each one moves, by code.
--
-- Changing the set later is data: an INSERT, or is_active = FALSE.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

INSERT INTO mines_hourly_point (label, material_category_id, sort_order, entry_id, updated_by)
SELECT v.label, c.material_category_id, v.sort_order, 'migration-147', 'migration-147'
  FROM (VALUES
      ('WEST SIDE 80mrl ORE',            'ORE',         10),
      ('PIT BOTTOM 35mrl ORE',           'ORE',         20),
      ('PIT BOTTOM LG',                  'ORE',         30),
      ('PIT BOTTOM OB',                  'OVERBURDEN',  40),
      ('WEST SIDE SILT',                 'SILT',        50),
      ('WEST SIDE OB',                   'OVERBURDEN',  60),
      ('BOTTOM SILT',                    'SILT',        70),
      ('WEST SIDE LG',                   'ORE',         80),
      ('WEST SIDE Re- Handling Boulder', 'REHANDLING',  90),
      ('COBP Feeding',                   'COB',        100),
      ('COBP Tailing',                   'COB',        110),
      ('DUMP-2 OB',                      'OVERBURDEN', 120),
      ('COBP LUMPS',                     'COB',        130),
      ('ETP',                            'MISC',       140),
      ('SOUTH TOP Re-handling boulder',  'REHANDLING', 150),
      ('SOUTH TOP SILT Re-handling',     'REHANDLING', 160),
      ('SOUTH SIDE OB',                  'OVERBURDEN', 170),
      ('(S.WEST) 80MRL OB',              'OVERBURDEN', 180),
      ('(S.WEST) LG',                    'ORE',        190),
      ('NORTH SIDE OB',                  'OVERBURDEN', 200),
      ('N.WEST OB',                      'OVERBURDEN', 210),
      ('MAIN HAUL ROAD OB',              'OVERBURDEN', 220),
      ('NORTH TOP OB',                   'OVERBURDEN', 230)
  ) AS v(label, cat_code, sort_order)
  JOIN material_category c ON c.code = v.cat_code
ON CONFLICT DO NOTHING;
