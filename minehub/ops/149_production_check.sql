-- ===========================================================================
-- 149 · Is it really applied on production?  READ-ONLY.
-- ===========================================================================
--
-- Run this against PRODUCTION (192.168.10.27 / corpappdb) as a role that can
-- read minehub.  It writes nothing, takes no locks beyond catalogue reads,
-- and is safe to run at any time of day.
--
--     psql -h 192.168.10.27 -d corpappdb -f 149_production_check.sql
--
-- ── WHY THIS EXISTS ────────────────────────────────────────────────────────
-- TWO different migrations are numbered 149:
--
--     149_hourly_production_column_identity.sql
--     149_the_history_table_admits_the_excavation_plan.sql
--
-- On DEVELOPMENT they were wrong in opposite directions, which is why the
-- log cannot be trusted to answer this on its own:
--
--     the history one      recorded 2026-12-08, but had NEVER RUN
--     the hourly one       had RUN, but was never recorded
--
-- So asking "is 149 applied?" returns yes or no depending on which of the two
-- you happen to mean, and checking the log answers for neither.  This script
-- ignores the log for the verdict and asks the schema itself, artefact by
-- artefact.  The log is reported too, but only as context.
--
-- ── WHAT IS AT STAKE ───────────────────────────────────────────────────────
-- If the history one has not run, filing the EXCAVATION plan fails outright:
-- plan_entry.py writes one history row per changed figure with plan_kind
-- 'EXCAVATION', the CHECK permits only DESPATCH and COBP, and because the
-- history INSERT shares the transaction with the figures, the whole save
-- rolls back with a 500.  The month does not land.  Nobody gets a partial
-- save to notice -- they get nothing.
-- ===========================================================================

\echo ''
\echo '=== where am I? (confirm this says corpappdb before reading on) ==='
SELECT current_database()  AS database,
       inet_server_addr()  AS host,
       current_user        AS connected_as,
       now()               AS checked_at;

\echo ''
\echo '=== THE VERDICT, from the schema itself ==='

WITH checks(ord, migration, artefact, found) AS (

  -- ── 149_the_history_table_admits_the_excavation_plan ────────────────────
  SELECT 1, 'history', 'plan_entry_hist_plan_kind_check admits EXCAVATION',
         EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conname = 'plan_entry_hist_plan_kind_check'
                    AND conrelid = to_regclass('minehub.plan_entry_hist')
                    AND pg_get_constraintdef(oid) LIKE '%EXCAVATION%')
  UNION ALL
  SELECT 2, 'history', 'comment on plan_entry_hist.plan_kind',
         col_description(to_regclass('minehub.plan_entry_hist'),
                         (SELECT ordinal_position
                            FROM information_schema.columns
                           WHERE table_schema = 'minehub'
                             AND table_name   = 'plan_entry_hist'
                             AND column_name  = 'plan_kind')) IS NOT NULL

  -- ── 149_hourly_production_column_identity ───────────────────────────────
  UNION ALL
  SELECT 3, 'hourly', 'table mines_hourly_point_label',
         to_regclass('minehub.mines_hourly_point_label') IS NOT NULL
  UNION ALL
  SELECT 4, 'hourly', 'mines_hourly_point gained all four columns',
         (SELECT count(*) FROM information_schema.columns
           WHERE table_schema = 'minehub' AND table_name = 'mines_hourly_point'
             AND column_name IN ('material_id','merged_into','merged_at','merged_by')) = 4
  UNION ALL
  SELECT 5, 'hourly', 'constraint ck_mines_hourly_point_not_self',
         EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conname  = 'ck_mines_hourly_point_not_self'
                    AND conrelid = to_regclass('minehub.mines_hourly_point'))
  UNION ALL
  SELECT 6, 'hourly', 'mines_hourly_trip.origin_point_id',
         EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = 'minehub' AND table_name = 'mines_hourly_trip'
                    AND column_name  = 'origin_point_id')
)
SELECT migration,
       artefact,
       CASE WHEN found THEN 'present' ELSE 'MISSING' END AS state,
       CASE WHEN found THEN 'ok'      ELSE 'ACTION NEEDED' END AS verdict
  FROM checks
 ORDER BY ord;

\echo ''
\echo '=== what the log CLAIMS for 149 (context only -- not the verdict) ==='
SELECT migration_id, applied_at, coalesce(description, '') AS description
  FROM minehub.schema_migration
 WHERE migration_id LIKE '149%'
 ORDER BY migration_id;

\echo ''
\echo '=== the two stems the log SHOULD hold, and whether it does ==='
SELECT want.migration_id,
       CASE WHEN sm.migration_id IS NULL
            THEN 'NOT RECORDED' ELSE 'recorded ' || sm.applied_at::date::text
       END AS log_state
  FROM (VALUES ('149_hourly_production_column_identity'),
               ('149_the_history_table_admits_the_excavation_plan'))
       AS want(migration_id)
  LEFT JOIN minehub.schema_migration sm USING (migration_id)
 ORDER BY 1;

\echo ''
\echo '=== 196, which DevOps reported as logged with no code behind it ==='
SELECT migration_id, applied_at FROM minehub.schema_migration
 WHERE migration_id LIKE '196%' ORDER BY 1;

\echo ''
\echo '=== has anything been filed through the plan screen at all? ==='
\echo '(0 rows here means no month of ANY plan has been filed since 127)'
SELECT plan_kind, count(*) AS history_rows
  FROM minehub.plan_entry_hist
 GROUP BY ROLLUP (plan_kind)
 ORDER BY plan_kind NULLS LAST;

\echo ''
\echo '=== done.  Any line reading ACTION NEEDED is covered in 149_WHAT_TO_DO.md ==='
