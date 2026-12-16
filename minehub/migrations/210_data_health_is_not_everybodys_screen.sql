-- 210 · Data Health gets a permission, and stops being open to anyone signed in
--
-- It has never had one. pageAccess.ts listed "data-health" in OPEN_PAGES
-- beside Weather, so every signed-in person saw it in the rail whatever their
-- grant said, and /api/data-health matched no rule in _PERMISSION_RULES and no
-- page in page_for_path -- so anyone with a session could read it directly,
-- rail entry or not.
--
-- THE ORIGINAL REASON IS WRITTEN DOWN, AND IT NO LONGER HOLDS. The note in
-- pageAccess.ts justified the openness by saying Data Health is open "for the
-- same reason the banners are" -- a staleness warning withheld from the person
-- acting on the figure is not a warning. That argument is sound, but the
-- banners it refers to were never built: useSectionHealth() is exported and
-- has NO callers anywhere in the frontend. So the openness was buying an
-- assurance nobody receives, and the mine has asked for the screen to be
-- Management's.
--
-- If the per-section banners are built later, this is the line to revisit:
-- they would need the figure without needing the page, and the honest answer
-- then is a second, narrower endpoint, not reopening this one.
--
--   platform.datahealth.view   the permission, in the Platform module
--   DATA_HEALTH_VIEWER         a role of exactly that one permission, so the
--                              mine can grant the screen to somebody by name
--                              from Access Control without making them
--                              Management
--   MANAGEMENT                 granted it, as asked
--
-- THE SUPERADMINS NEED NO ROW OF THEIR OWN HERE, but not for the reason 082
-- and 150 give. Those files say access.py "unions their permissions over the
-- whole permission table"; it does not. permissions_for() reads role_permission
-- rows like anybody else's. What actually covers the superadmins is a trigger:
--
--   permission_grants_owner  AFTER INSERT ON permission
--     FOR EACH ROW EXECUTE FUNCTION grant_new_permission_to_owner()
--
-- which writes the SUPERADMIN grant itself. Verified rather than assumed: the
-- rehearsal of this file saw three roles holding the new permission when the
-- INSERT below names only two, and SUPERADMIN holds a row for all 96
-- permissions, not none. The outcome the older notes describe is right; the
-- mechanism is the trigger, and a file that names the wrong one invites
-- somebody to "fix" the missing grant by hand.
--
-- NOT SENSITIVE. It discloses table names and the dates they were last written
-- to -- no tonnage, no rupees, no names. is_sensitive drives the warning on the
-- Roles screen, and marking this one would cry wolf against the entries that
-- really do expose identity documents and bank details.
--
-- NUMBER 210 ON PURPOSE. On 16 December 2026 the repo's highest file was 201
-- while schema_migration had already recorded a 207, and 205 and 206 each name
-- two files. 210 leaves room above all three.
--
-- Idempotent, no COMMIT: safe to rehearse inside a transaction and to re-run.

SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- 1. The permission ----------------------------------------------------------
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES ('platform.datahealth.view', 'Platform', 'See Data Health',
        'Open the Data Health screen: which feed last wrote, when, and how far '
        'behind it is. Shows table names and dates, no operational figures.',
        FALSE, 570)
ON CONFLICT (code) DO NOTHING;


-- 2. A role that grants exactly this and nothing else -------------------------
INSERT INTO role (code, name, description, is_system, status, created_by)
VALUES ('DATA_HEALTH_VIEWER', 'Data Health',
        'Read the Data Health screen. Grants nothing else.',
        FALSE, 'ACTIVE', 'migration-210')
ON CONFLICT (code) DO NOTHING;


-- 3. Who holds it -------------------------------------------------------------
INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-210'
  FROM role r, permission p
 WHERE r.code IN ('DATA_HEALTH_VIEWER', 'MANAGEMENT')
   AND p.code = 'platform.datahealth.view'
ON CONFLICT DO NOTHING;
