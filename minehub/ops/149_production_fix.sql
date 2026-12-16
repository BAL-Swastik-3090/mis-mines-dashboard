-- ===========================================================================
-- 149 · Repair.  Run ONLY the sections the check script marked ACTION NEEDED.
-- ===========================================================================
--
--     psql -h 192.168.10.27 -d corpappdb -f 149_production_fix.sql
--
-- Every section is guarded, so running one that was already applied changes
-- nothing and raises nothing.  Nothing here drops data.  The whole file runs
-- in one transaction: if any section fails, none of it lands.
--
-- The three ALTERs take ACCESS EXCLUSIVE.  A queued exclusive lock blocks
-- every reader behind it, so lock_timeout is set and the file fails cleanly
-- after five seconds rather than waiting on the server's 50.  If it times
-- out, find what is holding the table -- a pg_dump holds ACCESS SHARE on
-- everything for its whole run -- and come back when it is finished.  Do not
-- retry into it; four queued retries are what took the OEE tables down on
-- 10 November 2026.
--
--     SELECT pid, application_name, state, now() - xact_start AS age,
--            left(query, 60)
--       FROM pg_stat_activity
--      WHERE datname = current_database() AND xact_start IS NOT NULL
--      ORDER BY xact_start;
-- ===========================================================================

BEGIN;

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── SECTION 1 ──────────────────────────────────────────────────────────────
-- 149_the_history_table_admits_the_excavation_plan
--
-- This is the one that stops work.  Until it runs, filing the EXCAVATION
-- plan fails with a 500 and the month does not land.  The table is empty on
-- development, so the constraint scan is instant; check the row count on
-- production first if you want to know what it will scan.
--
-- Identical to the migration file, which is itself safe to re-run.

ALTER TABLE plan_entry_hist
  DROP CONSTRAINT IF EXISTS plan_entry_hist_plan_kind_check;

ALTER TABLE plan_entry_hist
  ADD CONSTRAINT plan_entry_hist_plan_kind_check
  CHECK (plan_kind IN ('DESPATCH', 'COBP', 'EXCAVATION'));

COMMENT ON COLUMN plan_entry_hist.plan_kind IS
  'DESPATCH / COBP / EXCAVATION -- which of the three plans the row belongs '
  'to, upper-cased from PLANS[kind].kind in routers/plan_entry.py. A fourth '
  'plan must widen this CHECK in the same branch that adds it: 128 added '
  'excavation without doing so and no month could be filed until 149.';

-- ── SECTION 2 ──────────────────────────────────────────────────────────────
-- 149_hourly_production_column_identity, the one artefact that was missing
-- on development even though the rest of that migration had run.
--
-- Guarded by its own DO block exactly as the migration file has it.  If the
-- check script reported this one present, this does nothing.
--
-- If it fails on a check violation rather than a duplicate, STOP: that means
-- a point is merged into itself, which is a data question and not a
-- migration one.  Find them with
--     SELECT point_id, label FROM minehub.mines_hourly_point
--      WHERE merged_into = point_id;

DO $$ BEGIN
    ALTER TABLE mines_hourly_point
        ADD CONSTRAINT ck_mines_hourly_point_not_self
        CHECK (merged_into IS NULL OR merged_into <> point_id);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- ── SECTION 3 ──────────────────────────────────────────────────────────────
-- If the check script showed artefacts MISSING for the hourly 149 beyond the
-- constraint above -- no mines_hourly_point_label table, missing columns,
-- no mines_hourly_trip.origin_point_id -- do NOT hand-write them here.
-- Run the migration file itself, which also seeds the point-to-location and
-- point-to-material mapping that those columns exist to hold:
--
--     psql -h 192.168.10.27 -d corpappdb \
--          -f minehub/migrations/149_hourly_production_column_identity.sql
--
-- It is guarded throughout (CREATE TABLE IF NOT EXISTS, ADD COLUMN IF NOT
-- EXISTS, and the seeding UPDATEs only touch rows where location_id and
-- material_id are both still NULL), so running it when it has already run
-- changes nothing.

COMMIT;

-- ===========================================================================
-- ── THE LOG ────────────────────────────────────────────────────────────────
-- Run this part separately, and only after the check script and the sections
-- above agree the schema is right.  It is deliberately not inside the
-- transaction above: recording is a statement about when something ran, and
-- it should be made on purpose.
--
-- PUT IN THE REAL DATE.  A row recorded as today, for something that ran in
-- November, is worse evidence than no row at all -- the timestamp is the
-- only record of when the migration really ran.  If the date is genuinely
-- unknown, say so in the description rather than inventing one.
--
-- Replace the two timestamps below before running.
-- ===========================================================================

-- INSERT INTO minehub.schema_migration (migration_id, applied_at, description)
-- VALUES ('149_hourly_production_column_identity',
--         TIMESTAMPTZ '2026-__-__ __:__',          -- <-- the real date
--         '149 - hourly production point identity; recorded after the fact')
-- ON CONFLICT (migration_id) DO NOTHING;

-- INSERT INTO minehub.schema_migration (migration_id, applied_at, description)
-- VALUES ('149_the_history_table_admits_the_excavation_plan',
--         TIMESTAMPTZ '2026-__-__ __:__',          -- <-- the real date
--         '149 - plan history admits EXCAVATION')
-- ON CONFLICT (migration_id) DO NOTHING;

-- If a row is already there but names a date the migration did not actually
-- run -- which is the whole reason this file exists -- correct it rather
-- than leaving it:
--
-- UPDATE minehub.schema_migration
--    SET applied_at  = TIMESTAMPTZ '2026-__-__ __:__',
--        description = description || ' (date corrected: recorded before it ran)'
--  WHERE migration_id = '149_the_history_table_admits_the_excavation_plan';
