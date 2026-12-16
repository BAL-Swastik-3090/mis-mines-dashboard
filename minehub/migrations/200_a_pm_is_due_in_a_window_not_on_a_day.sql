-- 200 · A PM is due in a window, not on a day
--
-- SAP's Plant Maintenance module already decides WHAT each machine needs and
-- WHEN it falls due. `sap_odata_api.mm_plant_maint_calibration` — misnamed;
-- it is the maintenance order / plan-call table, not calibration — carries
-- 48,608 calls, 9,523 of them for the mine (plant 1200) and 1,482 for COB
-- (plant 1210), with the plan number, the item, the call number, the start
-- date and the completion date. 470-2 has 149 calls behind it. Thirty-five
-- MAN tippers run on "MINES MAN__ CLIT TASK" at 14.4 days apart.
--
-- NONE OF THAT IS RE-CREATED HERE. What SAP does not do is decide which day
-- inside the due window a PM should land on so that the mine can still hit
-- its month. SAP knows an excavator is due at 500 engine hours; it does not
-- know that taking the only OB machine down on a blasting day, or three PRIMA
-- on one Sunday, costs the month its target. That sequencing is the mine's
-- judgement, and these four tables are where it is written down.
--
-- ── THE THREE GAPS THIS FILLS ──────────────────────────────────────────────
--
--   1. THE SAP FEED STOPS AT TODAY. Every one of those 48,608 rows has a
--      basic_start_date on or before the day it was read; nothing is
--      future-dated, because the feed carries orders already generated
--      (BA03, PM05) and not SAP's forward scheduling overview. A plan for
--      next month therefore cannot be read out of SAP as it stands. The
--      cycle CAN be — the average gap between a plan's own calls — so
--      `pm_plan` holds the cycle this platform learned, and the forward
--      dates are ours until the feed carries SAP's.
--
--   2. THE HIRED FLEET IS NOT IN SAP PM AT ALL. SANY, TATA-490, both
--      TATA-350s and the 210 have no row in zpm_equipment_master and no call
--      against them. PRIMA has 23 rows in the equipment master and zero
--      maintenance plans. Those machines do most of the overburden, and
--      nothing anywhere records whether they were serviced. `pm_plan.source`
--      = 'LOCAL' is how the mine states a plan SAP does not hold.
--
--   3. NOTHING CONNECTS A PM TO THE DAY'S PRODUCTION. Hence `pm_rule` and
--      `pm_blackout`: how many machines of a class may be down at once, how
--      many must stay available, and the days on which none may be.
--
-- ── WHY NOT asset_maintenance_schedule ─────────────────────────────────────
-- Migration 004 created it for "service every N hours, next due on this
-- date". It holds one row and has never been used. It answers a different
-- question — when is this machine next due — and answering it from here as
-- well would give the platform two schedules that disagree. It is left
-- alone; nothing in this file reads or writes it.
--
-- Idempotent, no transaction control: safe to rehearse inside a transaction
-- and safe to re-run.

SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ---------------------------------------------------------------------------
-- 1. The plan: a thing that comes round again
-- ---------------------------------------------------------------------------
-- One row per machine per recurring task. "470-7, ZAXIS-470-7 500 HRS, every
-- 45 days, one day long" is a plan. The individual service is a `pm_slot`.
--
-- `equipment_name` is TEXT and names the machine the way the mine does —
-- oee_equip_master.equipment_name for the fleet, and the SAP object
-- description for a COB item, which has no row in the fleet list. It is not a
-- foreign key: a COB rod mill is not in oee_equip_master, and a hired
-- excavator is not in SAP, so any single key would exclude half the plans
-- this table exists to hold.
CREATE TABLE IF NOT EXISTS pm_plan (
    pm_plan_id           bigserial PRIMARY KEY,
    scope                text NOT NULL
                         CHECK (scope IN ('MINES', 'COB')),
    equipment_name       text NOT NULL,
    equipment_class      text NOT NULL
                         CHECK (equipment_class IN ('EXCAVATOR', 'TIPPER',
                                                    'PLANT', 'OTHER')),
    -- Where the same machine sits in SAP, when it does. Null for the hired
    -- fleet, which is the point of recording it at all.
    sap_equipment_no     text,
    sap_maintenance_plan text,
    plan_text            text NOT NULL,
    work_centre          text,
    -- How often it comes round. Learned from SAP's own calls where SAP has
    -- them, typed by the mine where it does not.
    cycle_days           integer NOT NULL
                         CHECK (cycle_days BETWEEN 1 AND 366),
    -- How long the machine is out of service for it. A day-long excavator PM
    -- is 1. A COB electrical check that takes a shift is 0.5, and the
    -- scheduler treats it as occupying the day either way — the number is
    -- there so the availability arithmetic can tell them apart later.
    duration_days        numeric(4,2) NOT NULL DEFAULT 1
                         CHECK (duration_days > 0 AND duration_days <= 30),
    -- Which plan gives way when two want the same day. Lower goes first.
    -- The mine's order, not SAP's: the machine whose absence costs least is
    -- the one that moves.
    place_order          integer NOT NULL DEFAULT 100,
    -- The last service actually done, whatever recorded it. Seeded from SAP's
    -- newest completed call; moved on by this platform thereafter. It is the
    -- anchor the next due date is counted from.
    last_done_on         date,
    source               text NOT NULL DEFAULT 'LOCAL'
                         CHECK (source IN ('SAP', 'LOCAL')),
    is_active            boolean NOT NULL DEFAULT TRUE,
    remarks              text,
    created_at           timestamptz NOT NULL DEFAULT now(),
    created_by           text,
    updated_at           timestamptz NOT NULL DEFAULT now(),
    updated_by           text
);

-- One plan per machine per task. Re-importing from SAP updates rather than
-- duplicates, which is what makes the import safe to run twice.
CREATE UNIQUE INDEX IF NOT EXISTS ux_pm_plan_one_per_task
    ON pm_plan (scope, lower(btrim(equipment_name)), lower(btrim(plan_text)));
CREATE INDEX IF NOT EXISTS ix_pm_plan_scope  ON pm_plan (scope, is_active);
CREATE INDEX IF NOT EXISTS ix_pm_plan_class  ON pm_plan (equipment_class);

COMMENT ON TABLE pm_plan IS
    'A recurring maintenance task on one machine. Mirrors SAP where SAP holds '
    'it, and stands alone for the hired fleet SAP does not cover.';
COMMENT ON COLUMN pm_plan.last_done_on IS
    'Anchor for the next due date. Seeded from SAP''s newest completed call.';


-- ---------------------------------------------------------------------------
-- 2. The slot: one service, on one day
-- ---------------------------------------------------------------------------
-- `ideal_on` is what the cycle asked for and `on_date` is where it was put.
-- Keeping both is the whole value of the table: a month where every PM sits a
-- week off its ideal is a month with too little slack, and that is only
-- visible if the two dates are side by side.
CREATE TABLE IF NOT EXISTS pm_slot (
    pm_slot_id   bigserial PRIMARY KEY,
    pm_plan_id   bigint NOT NULL REFERENCES pm_plan (pm_plan_id)
                 ON DELETE CASCADE,
    -- The month this generation belongs to, as its first day. Regenerating a
    -- month replaces its own slots and leaves every other month alone.
    plan_month   date NOT NULL,
    on_date      date NOT NULL,
    ideal_on     date,
    status       text NOT NULL DEFAULT 'PLANNED'
                 CHECK (status IN ('PLANNED', 'DONE', 'SKIPPED')),
    -- ENGINE placed it by rule; HAND means somebody moved or added it, and a
    -- regeneration must not quietly undo that.
    placed_by    text NOT NULL DEFAULT 'ENGINE'
                 CHECK (placed_by IN ('ENGINE', 'HAND')),
    -- Why it sits where it sits, in words. A schedule nobody can argue with
    -- is a schedule nobody trusts.
    reason       text,
    -- Set when the rules could not be met and the slot was placed anyway.
    is_clash     boolean NOT NULL DEFAULT FALSE,
    done_on      date,
    created_at   timestamptz NOT NULL DEFAULT now(),
    created_by   text,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    updated_by   text
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_pm_slot_once_a_day
    ON pm_slot (pm_plan_id, on_date);
CREATE INDEX IF NOT EXISTS ix_pm_slot_month ON pm_slot (plan_month);
CREATE INDEX IF NOT EXISTS ix_pm_slot_date  ON pm_slot (on_date);

COMMENT ON TABLE pm_slot IS
    'One maintenance call placed on one day, with the date the cycle wanted '
    'and the reason it went elsewhere.';


-- ---------------------------------------------------------------------------
-- 3. The rules: how much of the fleet may be down at once
-- ---------------------------------------------------------------------------
-- One row per scope per class. `equipment_class` NULL is the scope's default
-- for a class with no row of its own.
CREATE TABLE IF NOT EXISTS pm_rule (
    pm_rule_id      bigserial PRIMARY KEY,
    scope           text NOT NULL CHECK (scope IN ('MINES', 'COB')),
    equipment_class text CHECK (equipment_class IN ('EXCAVATOR', 'TIPPER',
                                                    'PLANT', 'OTHER')),
    max_per_day     integer NOT NULL DEFAULT 1 CHECK (max_per_day >= 1),
    -- How many of this class must still be able to work. Advisory: the
    -- scheduler reports a breach rather than refusing to schedule, because a
    -- PM that is genuinely due is not cancelled by a busy month.
    min_available   integer,
    allow_sunday    boolean NOT NULL DEFAULT TRUE,
    -- Whether a PM may be placed on a day the holiday list stops work on.
    allow_holiday   boolean NOT NULL DEFAULT FALSE,
    remarks         text,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    updated_by      text
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_pm_rule_one_per_class
    ON pm_rule (scope, COALESCE(equipment_class, '*'));


-- ---------------------------------------------------------------------------
-- 4. The days nothing may be taken down
-- ---------------------------------------------------------------------------
-- Blasting days above all. The mine blasts about twice a month and the whole
-- pit stops for an hour each time; a machine in the workshop on that day
-- loses a shift it could not have worked anyway, so the PM is better spent
-- elsewhere. There is no blasting calendar anywhere on the platform, so these
-- are typed — which is also what makes them usable for a plant shutdown, an
-- inspection visit or a day the workshop is short-handed.
CREATE TABLE IF NOT EXISTS pm_blackout (
    pm_blackout_id bigserial PRIMARY KEY,
    scope          text NOT NULL CHECK (scope IN ('MINES', 'COB', 'ALL')),
    on_date        date NOT NULL,
    reason         text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    created_by     text
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_pm_blackout_one_per_day
    ON pm_blackout (scope, on_date);
CREATE INDEX IF NOT EXISTS ix_pm_blackout_date ON pm_blackout (on_date);


-- ---------------------------------------------------------------------------
-- 5. updated_at keeps itself
-- ---------------------------------------------------------------------------
-- set_updated_at() is the platform's own trigger function, from 001.
DROP TRIGGER IF EXISTS trg_pm_plan_updated ON pm_plan;
CREATE TRIGGER trg_pm_plan_updated BEFORE UPDATE ON pm_plan
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_pm_slot_updated ON pm_slot;
CREATE TRIGGER trg_pm_slot_updated BEFORE UPDATE ON pm_slot
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();


-- ---------------------------------------------------------------------------
-- 6. The starting rules
-- ---------------------------------------------------------------------------
-- MEASURED, NOT GUESSED. The first set of figures here was invented — one
-- excavator a day, two tippers, two of anything else — and the first real
-- generation put 133 services on 1 January and called 293 of them clashes,
-- because the mine's actual workload is nothing like that. SAP's own calls
-- for plant 1200 over the six months to December 2026 run at a MEDIAN OF 11
-- A DAY, p90 16, peak 19; COB runs at a median of 2, p90 4, peak 8. Divided
-- by cycle across the plans this platform imports, the steady-state demand is
-- 8.4 a day for the mine's fixed plant, 2.0 for tippers and 1.0 for
-- excavators, and 2.5 a day at COB.
--
-- So each limit is set a little above its own steady state: enough slack to
-- absorb a backlog, tight enough that an over-committed month still reports
-- itself. They are rows, not constants, because the planner is meant to argue
-- with them from the screen.
--
-- ONE THING THESE FIGURES DO NOT SAY. "One excavator a day" — the mine's own
-- practice, and what the planning workbook assumes — is about the DAY-LONG
-- workshop service. SAP's excavator plans also include seven-day CLIT checks,
-- which are not day-long and should not consume an excavator's slot. Until
-- pm_plan.duration_days is used to tell the two apart, the limit has to cover
-- both, which is why it is 2 and not 1.
INSERT INTO pm_rule (scope, equipment_class, max_per_day, min_available,
                     allow_sunday, allow_holiday, remarks, updated_by)
VALUES
  ('MINES', 'EXCAVATOR', 2, 6, TRUE,  FALSE,
   'Steady state is 1.0 a day. Two allows a day-long service and a weekly '
   'check to fall together. Six must stay able to dig.', 'migration-200'),
  ('MINES', 'TIPPER',    3, 24, FALSE, FALSE,
   'Steady state is 2.0 a day across 35 tippers on a fortnightly cycle. '
   'Not on Sunday: Sunday is the day the haulage needs every truck.',
   'migration-200'),
  ('MINES', NULL,        10, NULL, TRUE, FALSE,
   'Pumps, transformers, DG sets, dozers, graders, drills, tankers. Steady '
   'state is 8.4 a day, and SAP raises a median of 11 across the mine.',
   'migration-200'),
  ('COB',   'PLANT',     5, NULL, TRUE, FALSE,
   'Pumps, tables, screens and mills. Steady state is 2.5 a day and SAP''s '
   'own p90 is 4, so four leaves no slack at all for a backlog and five does.',
   'migration-200'),
  ('COB',   NULL,        5, NULL, TRUE, FALSE,
   'Anything else at COB.', 'migration-200')
ON CONFLICT (scope, COALESCE(equipment_class, '*')) DO NOTHING;


-- ---------------------------------------------------------------------------
-- 7. Who may read it and who may change it
-- ---------------------------------------------------------------------------
-- Reading is cheap, as with the organisation chart: a maintenance plan that
-- only the planner can see is a plan the shift in-charge works around rather
-- than to. Changing it is not — moving a PM moves a machine out of the
-- month's production, which is why it is sensitive.
--
-- The superadmins need no grant: access.py unions their permissions over the
-- whole permission table, so a permission added later is theirs the moment it
-- exists.
--
-- ── FIRST, A REPAIR THAT HAS NOTHING TO DO WITH MAINTENANCE ────────────────
-- `permission` and `role` both carry rows inserted with an explicit id at some
-- point, which does not advance the sequence. On devappdb on 13 Dec 2026 the
-- permission table's highest id was 165 and its sequence stood at 77; role's
-- highest was 107 against a sequence of 21. So **every migration that inserts
-- a permission or a role fails on this database** with a duplicate key on the
-- primary key — not on the code, on the id — and will go on failing until the
-- sequences are moved. This file hit it on its first rehearsal.
--
-- setval to the current maximum is safe where the sequence is already right
-- (it sets it to what it would have been) and is the only thing that makes
-- the inserts below run at all. It is done here rather than left for somebody
-- to discover because the failure looks like a bug in whichever migration
-- happens to be next.
SELECT setval(pg_get_serial_sequence('minehub.permission', 'permission_id'),
              GREATEST((SELECT max(permission_id) FROM permission), 1), TRUE);
SELECT setval(pg_get_serial_sequence('minehub.role', 'role_id'),
              GREATEST((SELECT max(role_id) FROM role), 1), TRUE);

INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES
  ('pm.view', 'Maintenance', 'See the PM plan',
   'Open the preventive-maintenance calendar and the equipment-by-day grid '
   'for the mine and for COB, and read which machine is down on which day.',
   FALSE, 560),
  ('pm.manage', 'Maintenance', 'Change the PM plan',
   'Generate a month''s schedule, move a service to another day, add or '
   'retire a maintenance plan, and set the rules for how much of the fleet '
   'may be down at once.', TRUE, 561)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role (code, name, description, is_system, status, created_by)
VALUES ('PM_PLANNER', 'PM Plan · Planner',
        'Read and build the preventive-maintenance calendar for the mine and '
        'COB. Grants nothing else.',
        FALSE, 'ACTIVE', 'migration-200')
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-200'
  FROM role r, permission p
 WHERE r.code IN ('PM_PLANNER', 'MANAGEMENT')
   AND p.code IN ('pm.view', 'pm.manage')
ON CONFLICT DO NOTHING;


-- ---------------------------------------------------------------------------
-- 8. Guards
-- ---------------------------------------------------------------------------
DO $guard$
DECLARE missing text;
BEGIN
    SELECT string_agg(t, ', ') INTO missing
      FROM unnest(ARRAY['pm_plan', 'pm_slot', 'pm_rule', 'pm_blackout']) t
     WHERE to_regclass('minehub.' || t) IS NULL;
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'migration 200 did not create: %', missing;
    END IF;

    IF (SELECT count(*) FROM pm_rule) < 5 THEN
        RAISE EXCEPTION 'migration 200: the starting rules are not all there';
    END IF;

    IF (SELECT count(*) FROM permission
         WHERE code IN ('pm.view', 'pm.manage')) <> 2 THEN
        RAISE EXCEPTION 'migration 200: the two permissions are not both there';
    END IF;
END;
$guard$;
