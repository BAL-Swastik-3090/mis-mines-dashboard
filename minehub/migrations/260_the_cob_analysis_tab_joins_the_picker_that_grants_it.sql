-- 260 · COB Analysis joins the Daily Data Entry picker
--
-- ── WHAT WAS WRONG ──────────────────────────────────────────────────────────
-- The Daily Entry Hub has thirteen forms behind its fourteen sidebar entries
-- (Shifting Actual and Shifting Plan are one job and one role, 139). Twelve
-- of the thirteen have a role in the DAILY_DATA_ENTRY group, so the grant
-- dialog reads "0 of 12 selected" and COB Analysis is simply not offered.
--
-- It is not a missing permission. Migration 235 created cob.view and cob.edit
-- and pageAccess.ts gates "entry-cob-analysis" on exactly those two. What 235
-- did not do is wrap them in a role, so the only holders are MANAGEMENT and
-- the superadmins (who hold every permission by union, see 082). There is no
-- way to give one named person the COB tab and nothing else -- which is the
-- whole point of the group, and the way the other twelve forms work.
--
-- So this is the tenth-form case roleGroups.ts was written for: the role is
-- declared here with group_code set, and both access screens pick it up with
-- no .tsx change at all.
--
-- ── WHAT IT DOES ────────────────────────────────────────────────────────────
--   ENTRY_COB   a role of cob.view + cob.edit + platform.comment.write,
--               in the DAILY_DATA_ENTRY group, exactly like the other twelve
--
-- Nothing is revoked and no permission is created. MANAGEMENT keeps both COB
-- permissions it already holds (235); granting them again through a role it
-- does not have would change nothing either way.
--
-- Idempotent, no COMMIT: safe to rehearse inside a transaction and to re-run.

SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


INSERT INTO role (code, name, description, group_code, is_system, status, created_by)
VALUES ('ENTRY_COB', 'Entry · COB Analysis',
        'File the COB plant''s shift analysis: Cr2O3, FeO and moisture for '
        'each stream, three shifts a day. AMIRA''s chromium balance reads the '
        'tailings grade and the feed moisture straight out of it.',
        'DAILY_DATA_ENTRY', FALSE, 'ACTIVE', 'migration-260')
ON CONFLICT (code) DO NOTHING;

-- A re-run on a database where the role already exists outside the group --
-- somebody creating it by hand from the Roles screen -- still lands it in the
-- picker, which is the only reason this migration exists.
UPDATE role
   SET group_code = 'DAILY_DATA_ENTRY', updated_at = now()
 WHERE code = 'ENTRY_COB'
   AND group_code IS DISTINCT FROM 'DAILY_DATA_ENTRY';

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-260'
  FROM role r, permission p
 WHERE r.code = 'ENTRY_COB'
   AND p.code IN ('cob.view', 'cob.edit', 'platform.comment.write')
ON CONFLICT DO NOTHING;
