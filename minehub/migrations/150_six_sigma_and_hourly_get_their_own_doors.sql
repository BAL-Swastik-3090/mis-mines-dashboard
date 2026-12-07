-- 150 · Six Sigma Analysis gets its own door; Hourly Production gets a column-manager role
--
-- Both screens are to be granted user by user from Access Control, with the
-- superadmins and Management holding them by default.
--
-- ── SIX SIGMA ANALYSIS ──────────────────────────────────────────────────────
-- It has never had a permission of its own. pageAccess.ts gated it on
-- dashboard.mis and auth.py mapped /api/six-sigma to the "mis" page, so every
-- one of the people who may read the MIS dashboard could also open it. That
-- is wider than the screen should be: its project portfolio prices the
-- mine's losses and the AMIRA chromium loss in rupees and names the KAM who
-- owns each one. The same separation migration 082 made for AMIRA.
--
--   dashboard.sixsigma        the permission, in the Dashboards module
--   SIX_SIGMA_VIEWER          a role of exactly that one permission, to give
--                             to anyone else by name from Access Control
--   MANAGEMENT                granted it, as asked
--
-- THE SUPERADMINS NEED NOTHING HERE, for the reason 082 gives: access.py
-- unions their permissions over the whole permission table, so a permission
-- added later is theirs the moment it exists.
--
-- ── HOURLY PRODUCTION ───────────────────────────────────────────────────────
-- Already in Access Control: "Entry · Hourly Production" (migration 146) in
-- the Daily Data Entry picker, and Management holds view, edit and manage
-- (149). What was missing is a way to let one named person manage the
-- sheet's columns -- rename, merge, retire, set a column's area / mRL /
-- material -- without making them Management. HOURLY_MANAGER is that role.
-- It is NOT put in the Daily Data Entry group: that picker offers one form
-- each, and this is an administrative right over the form, not a form.
--
-- The three hourly permissions also move to 520-522. 146 gave them 514-515,
-- which the Contribution Rate permissions (the developer's 143) also took,
-- so the two lists interleaved on the Roles screen. sort_order is display
-- order only; nothing reads it for access.
--
-- Idempotent, no COMMIT: safe to rehearse inside a transaction and to re-run.

SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- 1. Six Sigma Analysis ------------------------------------------------------
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES ('dashboard.sixsigma', 'Dashboards', 'Six Sigma Analysis',
        'The DMAIC statistics and the AI-suggested project portfolio, with the '
        'rupee value of each loss and the KAM who owns it',
        -- Sensitive: it prices losses and names owners, like AMIRA.
        TRUE, 34)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role (code, name, description, is_system, status, created_by)
VALUES ('SIX_SIGMA_VIEWER', 'Six Sigma Analysis',
        'Read the Six Sigma Analysis screen. Grants nothing else.',
        FALSE, 'ACTIVE', 'migration-150')
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-150'
  FROM role r, permission p
 WHERE r.code IN ('SIX_SIGMA_VIEWER', 'MANAGEMENT')
   AND p.code = 'dashboard.sixsigma'
ON CONFLICT DO NOTHING;


-- 2. Hourly Production: the column manager ---------------------------------
INSERT INTO role (code, name, description, is_system, status, created_by)
VALUES ('HOURLY_MANAGER', 'Hourly Production · Manage columns',
        'Enter the hourly production report and manage its columns: rename, '
        'merge, retire, and set a column''s area, mRL and material.',
        FALSE, 'ACTIVE', 'migration-150')
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-150'
  FROM role r, permission p
 WHERE r.code = 'HOURLY_MANAGER'
   AND p.code IN ('hourly.view', 'hourly.edit', 'hourly.manage')
ON CONFLICT DO NOTHING;

-- Management already holds all three (146, 149); restated so a database built
-- from these files alone ends in the same place.
INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-150'
  FROM role r, permission p
 WHERE r.code = 'MANAGEMENT'
   AND p.code IN ('hourly.view', 'hourly.edit', 'hourly.manage')
ON CONFLICT DO NOTHING;

UPDATE permission SET sort_order = 520 WHERE code = 'hourly.view'   AND sort_order IS DISTINCT FROM 520;
UPDATE permission SET sort_order = 521 WHERE code = 'hourly.edit'   AND sort_order IS DISTINCT FROM 521;
UPDATE permission SET sort_order = 522 WHERE code = 'hourly.manage' AND sort_order IS DISTINCT FROM 522;


-- ---------------------------------------------------------------------------
-- What this migration does NOT do
-- ---------------------------------------------------------------------------
-- It revokes nothing. Nobody held a Six Sigma permission row; people reached
-- it through dashboard.mis, which they keep for the MIS dashboard. The door
-- closes in code: pageAccess.ts asks for dashboard.sixsigma, auth.py no
-- longer maps /api/six-sigma to the "mis" page, and main.py requires
-- dashboard.sixsigma on that prefix. Apply this BEFORE that code is deployed,
-- or Management cannot open the screen until it is.
