-- 182 · Six Sigma — the dashboard's login may read the breakdown register
-- ===========================================================================
--
-- The Six Sigma page's breakdown analysis (contingency, distribution,
-- Weibull, Kruskal-Wallis, FMEA, completeness) reads the mine's Why-Why
-- breakdown register:
--
--   mpicc.mpicc_whywhy_analysis   one row per breakdown, with its RCA
--   mpicc.mpicc_whywhy_rows       the why-why answers for each
--
-- Migration 095 gave the dashboard its own login, mines_app, with read access
-- to the schemas it used then. mpicc was not one of them. A development
-- machine signed in as an administrator reads the register and draws every
-- chart; production, signed in as mines_app, is refused, and the page says
-- "The breakdown register is empty".
--
-- This grants READ ONLY, on those two tables only. Nothing else in mpicc, and
-- no write of any kind. Only the Six Sigma page reads mpicc.
--
-- To be run by a DBA role (it must be able to grant on mpicc). Safe to run
-- twice. No BEGIN / COMMIT: it can be rehearsed in a transaction.

SET lock_timeout = '5s';

GRANT USAGE ON SCHEMA mpicc TO mines_app;
GRANT SELECT ON mpicc.mpicc_whywhy_analysis, mpicc.mpicc_whywhy_rows TO mines_app;
