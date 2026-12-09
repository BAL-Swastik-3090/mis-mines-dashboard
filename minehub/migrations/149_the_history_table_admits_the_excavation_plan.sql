-- 149 · The plan history table admits the excavation plan
-- ===========================================================================
--
-- plan_entry_hist was built by migration 127 for the two plans that existed
-- then:
--
--     plan_kind varchar(16) NOT NULL CHECK (plan_kind IN ('DESPATCH', 'COBP'))
--
-- Migration 128 added a THIRD plan -- excavation -- and did not widen it.
-- routers/plan_entry.py writes one history row per changed figure, with
-- plan_kind taken from the plan itself, so filing a month of excavation
-- sends 'EXCAVATION' into a column that permits two words and not that one.
--
-- ── IT HAS NEVER WORKED, AND NOTHING SAID SO ────────────────────────────────
-- The INSERT is inside the same transaction as the rows, so the CheckViolation
-- takes the whole save down: the figures do not land either. Every attempt to
-- file the excavation plan through this screen has failed with a 500 naming a
-- constraint.
--
-- plan_entry_hist holds ZERO rows today, for any plan. That is the evidence:
-- not one month of any of the three has been filed through the screen since
-- 127 was applied. The 403 December excavation rows that ARE in the database
-- were put there another way, which is why nobody had hit this.
--
-- Found on 8 December 2026 by an end-to-end test of the upload -- filing a
-- fabricated January 2027 into an empty month, which is exactly the path a
-- person takes and exactly the path no automated check covered.
--
-- ── WHY THE SPELLING IS 'EXCAVATION' ────────────────────────────────────────
-- Not a choice: it is what the writer already sends. PLANS['excavation'].kind
-- is 'excavation' and the router upper-cases it, the same way 'despatch'
-- becomes 'DESPATCH'. 'COBP' is the one special case, spelled out in the
-- router because the plan's kind is 'cobp' and upper-casing it gives the same
-- four letters. So the column widens to meet the code rather than the code
-- bending to the column -- the stored word stays the plan's own name.
--
-- ── THE LOCK ────────────────────────────────────────────────────────────────
-- ADD CONSTRAINT takes ACCESS EXCLUSIVE and validates every existing row.
-- The table is empty, so the scan is instant -- but a queued exclusive lock
-- blocks readers behind it whatever the scan costs, so lock_timeout is set
-- here exactly as on a migration that touches a million rows.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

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
