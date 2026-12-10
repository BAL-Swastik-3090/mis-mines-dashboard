-- 161 — Two records may disagree about one machine
--
-- ── WHAT BREAKS WITHOUT THIS ────────────────────────────────────────────────
--
-- Migration 117 made availability_event allow exactly ONE open window per
-- machine:
--
--     CREATE UNIQUE INDEX availability_event_one_open_per_asset
--         ON availability_event (asset_id) WHERE ended_at IS NULL ...
--
-- Its reason was good and still is: "A machine is in ONE state at a time.
-- Without this, two open windows make 'what state is this machine in' a
-- question with two answers, and the Shift Board would show whichever the
-- planner happened to read first."
--
-- The pre-deployment sheet (migration 160) writes to the same table under its
-- own source, 'PRE_DEPLOYMENT', and closes only its own rows — deliberately,
-- because the sheet is not entitled to release a hold the workshop put on.
-- So on any machine the handover already has an open row for, the sheet
-- closes nothing, inserts, and hits this index.
--
-- The failure is a 500 on the Record button, and it is not an edge case. On
-- the dev snapshot it is 5 machines in 78 only because HOTO has barely been
-- used there. Once the handover runs on every shift, every machine handed
-- over has an open row — and the sheet stops working on all of them.
--
-- ── WHY THE INDEX CHANGES RATHER THAN THE SHEET ─────────────────────────────
--
-- There were three ways out and two of them are worse.
--
-- The sheet could close whatever it finds open. That is what the code did
-- before 09 December, and it silently released a HOTO hold that was standing
-- on a live critical brake defect. Nobody would have seen it go.
--
-- The sheet could get a table of its own. Then the estate carries two tables
-- that each claim to say whether a machine can work, drifting apart within a
-- week — which it already has once, in capacity against manpower, and that
-- pair has never been reconciled.
--
-- So the model changes instead: ONE OPEN WINDOW PER SOURCE. The handover says
-- what the fitter found, the sheet says what the supervisor expects, and both
-- stand. They are two different activities done by two different people at
-- two different moments, and the gap between them is worth more than either
-- reading alone — a machine declared available at 7am that the handover has
-- locked is a question somebody needs to answer before it is a number on a
-- board.
--
-- ── WHAT ANSWERS "WHAT STATE IS THIS MACHINE IN" NOW ────────────────────────
--
-- 117's worry was that two open windows leave the Shift Board reading
-- whichever row came back first. That is answered in code, and it was already
-- answered before this migration was written: readiness.py reads EVERY open
-- row for a machine and takes the worst of them —
--
--     elif any(s in BLOCKING_MACHINE_STATES for s in hold_states):
--
-- so a machine is down if ANY record says it is down, whoever wrote it. There
-- is no race to lose, and the safe answer wins by construction rather than by
-- arrival order. operations.py reads the same way (NOT EXISTS ... state IN).
--
-- The rule, stated plainly: ANY OPEN HOLD HOLDS THE MACHINE. A source cannot
-- release another source's hold, and cannot overrule one by disagreeing.
--
-- ── WHAT STAYS GUARANTEED ───────────────────────────────────────────────────
--
-- One open window per machine PER SOURCE. The sheet still cannot open two
-- breakdowns on one tipper; neither can the handover. What is now allowed is
-- exactly the thing the design needs and nothing else.

SET lock_timeout = '5s';

-- The new guarantee goes on FIRST, so the table is never unprotected between
-- the two statements. It is strictly weaker than the index it replaces, so it
-- cannot fail to build wherever the old one held.
CREATE UNIQUE INDEX IF NOT EXISTS availability_event_one_open_per_asset_source
    ON availability_event (asset_id, source)
 WHERE ended_at IS NULL AND asset_id IS NOT NULL;

DROP INDEX IF EXISTS availability_event_one_open_per_asset;

COMMENT ON INDEX availability_event_one_open_per_asset_source IS
    'One open availability window per machine PER SOURCE. Replaces '
    'availability_event_one_open_per_asset (migration 117), which allowed one '
    'per machine outright and so forbade the pre-deployment sheet and the '
    'handover from describing the same machine differently. Which state the '
    'machine is actually in is decided in readiness.py, which reads every '
    'open row and takes the worst: any open hold holds the machine. '
    'See migration 161.';
