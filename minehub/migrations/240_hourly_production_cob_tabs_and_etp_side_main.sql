-- 240: Enter Hourly Production -- two COB tabs, and ETP Side becomes a main location.
--
-- 1. Two more material tabs after Re-Handling: COB Feed and COB Tailing.
--    Both are the portal's COB category. COB Tailing is its "COB Tailing"
--    material -- the material the old sheet's "COBP Tailing" column already
--    carries, so that column's point is reused, not duplicated. COB Feed names
--    no material, as the old "COBP Feeding" column names none, so that one is
--    reused too.
-- 2. ETP Side is needed every day, ORE Plot only now and then: they swap
--    places. ETP Side takes ORE Plot's position among the main locations
--    (second, after COBP); ORE Plot goes to ETP Side's place among the
--    additional locations, behind the "+" button.
--
-- The form, the save and the Excel download read both lists from these
-- tables (migration 205); nothing in the code names a tab or a location.
-- No trip moves: trips sit on points, and the Hourly Production MIS reads
-- them by material, so no figure changes.
--
-- Safe to run twice. To take a tab away later, set is_active = FALSE; never
-- delete (trips stay on their points either way).

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

INSERT INTO mines_hourly_grid_material (code, label, material_category_id, material_id, sort_order, updated_by)
SELECT v.code, v.label, c.material_category_id, m.material_id, v.sort_order, 'migration-240'
  FROM (VALUES
      ('COBF', 'COB Feed',    'COB', NULL,          60),
      ('COBT', 'COB Tailing', 'COB', 'COB-TAILING', 70)
  ) AS v(code, label, cat_code, mat_code, sort_order)
  JOIN material_category c ON c.code = v.cat_code
  LEFT JOIN material m ON m.code = v.mat_code
ON CONFLICT (code) DO NOTHING;

UPDATE mines_hourly_grid_location g
   SET is_additional = v.is_additional, sort_order = v.sort_order,
       updated_at = now(), updated_by = 'migration-240'
  FROM (VALUES
      ('ETP',        FALSE,  20),
      ('STACK-YARD', TRUE,  240)
  ) AS v(code, is_additional, sort_order)
  JOIN location l ON l.code = v.code
 WHERE g.location_id = l.location_id
   AND (g.is_additional, g.sort_order) IS DISTINCT FROM (v.is_additional, v.sort_order);
