-- 151 · Hourly Production MIS gets its own door
--
-- The dashboard built over the Hourly Production form (the IMS department's
-- "KCM Hourly Production MIS"): day, shift and clock-hour performance, the
-- shortfall priced in rupees, and a scorecard that RATES EACH KAM BY NAME.
--
-- That last part is why it is not simply opened to hourly.view: the people
-- who type the hourly sheet (ENTRY_HOURLY) hold hourly.view, and a screen that
-- grades their shift in-charges is not theirs to read by default. The same
-- separation 150 made for Six Sigma Analysis.
--
--   dashboard.hourly          the permission, in the Dashboards module
--   HOURLY_MIS_VIEWER         a role of exactly that one permission, to give
--                             to anyone else by name from Access Control
--   MANAGEMENT                granted it, as asked
--
-- THE SUPERADMINS NEED NOTHING HERE: access.py unions their permissions over
-- the whole permission table, so a permission added later is theirs the
-- moment it exists.
--
-- Reads only the form's own tables (146-149), tipper_class and the IBM
-- bulletin; creates no table. Idempotent, no COMMIT: safe to rehearse inside a
-- transaction and to re-run.

SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES ('dashboard.hourly', 'Dashboards', 'Hourly Production MIS',
        'Shift, day and KAM performance from the hourly production report, '
        'with the controllable shortfall priced in rupees and a scorecard per KAM',
        -- Sensitive: it rates named people and prices losses.
        TRUE, 35)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role (code, name, description, is_system, status, created_by)
VALUES ('HOURLY_MIS_VIEWER', 'Hourly Production MIS',
        'Read the Hourly Production MIS dashboard. Grants nothing else.',
        FALSE, 'ACTIVE', 'migration-151')
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-151'
  FROM role r, permission p
 WHERE r.code IN ('HOURLY_MIS_VIEWER', 'MANAGEMENT')
   AND p.code = 'dashboard.hourly'
ON CONFLICT DO NOTHING;

-- Apply this BEFORE the code that asks for dashboard.hourly is deployed, or
-- Management cannot open the screen until it is.
