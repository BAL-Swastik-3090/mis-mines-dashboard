-- 206: Enter Hourly Production gets a fifth material tab, Re-Handling.
--
-- The grid's materials are rows of mines_hourly_grid_material (migration
-- 205); the form and the save read that list, nothing in the code names
-- them. Re-Handling is the portal's REHANDLING category and its one
-- material, REHANDLING -- the same pair the old sheet's re-handling
-- columns carried, so those columns' points are reused, not duplicated.
--
-- Idempotent: ON CONFLICT (code) DO NOTHING. To take the tab away later,
-- set is_active = FALSE; never delete (trips stay on their points either way).

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

INSERT INTO mines_hourly_grid_material (code, label, material_category_id, material_id, sort_order, updated_by)
SELECT 'REH', 'Re-Handling', c.material_category_id, m.material_id, 50, 'migration-206'
  FROM material_category c
  LEFT JOIN material m ON m.code = 'REHANDLING' AND m.material_category_id = c.material_category_id
 WHERE c.code = 'REHANDLING'
ON CONFLICT (code) DO NOTHING;
