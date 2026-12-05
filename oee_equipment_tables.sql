-- Equipment master and the monthly ORE/OB excavation plan.
--
-- RUN THIS ON THE MINEHUB POSTGRES (the corpappdb server), not on balcorpdb.
-- It is deliberately not a numbered migration: schema changes on this project
-- are applied straight to production and are not committed.
--
-- WHY HERE AND NOT IN MYSQL. Both tables hold the mine's own data, entered
-- through this application, so they belong with the rest of the application's
-- data in minehub -- the same reasoning as minehub.desilting_plan. The hours
-- they are applied to live in balcorpdb (mines_tipper_details) and in SAP, so
-- these tables CANNOT be joined to them in SQL. The services read the fleet
-- and the month's plan into memory and do the matching in Python.
--
-- WHAT THEY REPLACE. Two hardcoded lists in services/lcm.py:
--     ORE_MACHINES = TATA-470(7), TATA-470(2)
--     OB_MACHINES  = TATA-370(5), TATA-370(4), TATA-220(8)
-- Those two lists decide which machine's lost hours land in the Ore bucket and
-- which in the OB bucket, and therefore both multiplying factors, every head in
-- the loss matrix, and the controllable/non-controllable split of the rupee
-- value. Moving one machine between them moves all of it.


-- ---------------------------------------------------------------------------
-- 1. THE FLEET
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS minehub.oee_equip_master (
    id              serial       PRIMARY KEY,

    -- THE KEY EVERYTHING ELSE MATCHES ON, and the only one the whole fleet
    -- has. Hired machines are not Balasore assets, so SAP has never heard of
    -- them and they carry no equipment number; the IMOS shift log is matched
    -- on name and short code. The name is therefore the one identifier that
    -- exists for all ten machines, which is why it -- not the serial id -- is
    -- what the plan table references.
    --
    -- SPELLING IS LOAD-BEARING. 'TATA-470(7)' is matched against the shift
    -- log; a renamed or re-spaced row silently stops matching and the machine
    -- contributes no hours. The entry screen offers a picklist from this
    -- table for exactly that reason, and ON UPDATE CASCADE below carries a
    -- correction through to the plans rather than orphaning them.
    equipment_name  varchar(60)  NOT NULL UNIQUE,

    -- OWN or HIRED. This is not cosmetic: it decides where the machine's
    -- downtime is read from. Own machines have a SAP equipment number and
    -- their breakdown and PM come from SAP; hired machines have none, and
    -- theirs is written into mines_tipper_details.breakdown and .maintenance
    -- by the shift log. The OEE table already prints which of the two each
    -- row used, under BD HRS.
    category        varchar(10)  NOT NULL
                    CHECK (category IN ('OWN', 'HIRED')),

    -- ACTIVE machines are the fleet the plan must cover and the OEE table
    -- reports on. INACTIVE holds a machine out WITHOUT deleting it, which
    -- matters because its past plans and past hours stay valid -- a deleted
    -- row would take its history with it.
    --
    -- Three groups are held out today, each for a different reason, and all
    -- three were comments in the source until now:
    --   EV 1 / EV 2            data exists; the mine has not given their
    --                          ideal capacity, so OEE cannot be computed
    --   TATA-370(6)            in the SAP fleet master, never once in the
    --                          shift log, so there is no production to measure
    --   EV LOADER / EV GRADER  a wheel loader and a motor grader, not
    --                          excavators at all
    status          varchar(10)  NOT NULL DEFAULT 'ACTIVE'
                    CHECK (status IN ('ACTIVE', 'INACTIVE'))
);

COMMENT ON TABLE  minehub.oee_equip_master IS
    'Excavator fleet for the OEE and LCM sections. equipment_name is the key '
    'the IMOS shift log and the monthly excavation plan both match on.';
COMMENT ON COLUMN minehub.oee_equip_master.category IS
    'OWN = breakdown and PM from SAP; HIRED = from the IMOS shift log';
COMMENT ON COLUMN minehub.oee_equip_master.status IS
    'ACTIVE machines must carry an ORE/OB assignment each month';


-- ---------------------------------------------------------------------------
-- 2. THE MONTHLY PLAN
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS minehub.oee_equip_exc_plan (
    id              serial       PRIMARY KEY,

    -- THE FIRST OF THE MONTH, ALWAYS. Stored as a real date rather than
    -- 'YYYY-MM' text so a period is selected with an ordinary BETWEEN and
    -- sorts correctly; the CHECK is what stops two spellings of one month
    -- ever existing. The plan is set at the start of the month and applies to
    -- the whole of it -- a machine switched mid-month still counts whole-month
    -- to its planned bucket, and the mine explains the deviation. That is the
    -- mine's decision, and it is why there is no effective-from/to here.
    plan_month      date         NOT NULL
                    CHECK (EXTRACT(DAY FROM plan_month) = 1),

    -- References the master by NAME, not by id. The name is what the shift
    -- log is matched on, so keying the plan by it means a plan row cannot
    -- point at a machine the matching cannot find. ON UPDATE CASCADE carries
    -- a corrected spelling through; there is deliberately no ON DELETE, so a
    -- master row with plans against it cannot be deleted -- use status
    -- INACTIVE instead.
    equipment_name  varchar(60)  NOT NULL
                    REFERENCES minehub.oee_equip_master (equipment_name)
                    ON UPDATE CASCADE,

    -- ORE or OB. One or the other, never both and never a share: the mine
    -- assigns a machine to one activity for the month, and all of its lost
    -- hours go to that bucket. A machine that then digs the other material is
    -- a deviation the mine explains -- the OEE table's own ORE/OB column,
    -- which is measured from what the machine actually moved, is where that
    -- becomes visible.
    material_type   varchar(3)   NOT NULL
                    CHECK (material_type IN ('ORE', 'OB')),

    -- Who entered or last revised this row, and when.
    entry_id        varchar(32)  NOT NULL,
    entry_date      timestamptz  NOT NULL DEFAULT now(),

    -- ONE ASSIGNMENT PER MACHINE PER MONTH. This is the constraint the whole
    -- calculation rests on. A machine present twice in a month would have its
    -- hours counted into both buckets, which inflates both denominators and
    -- changes every head in the matrix with nothing on screen to show it.
    UNIQUE (plan_month, equipment_name)
);

COMMENT ON TABLE  minehub.oee_equip_exc_plan IS
    'Monthly ORE/OB assignment per excavator, entered via "Equipment '
    'Excavation Plan". Replaces the hardcoded ORE_MACHINES/OB_MACHINES lists.';
COMMENT ON COLUMN minehub.oee_equip_exc_plan.plan_month IS
    'First day of the month the assignment applies to';
COMMENT ON COLUMN minehub.oee_equip_exc_plan.material_type IS
    'ORE or OB -- which bucket this machine''s lost hours are counted into';

-- A month is read whole, every time. The UNIQUE constraint above already
-- indexes (plan_month, equipment_name) with plan_month leading, so a
-- "give me this month" lookup is served and no further index is needed.


-- ---------------------------------------------------------------------------
-- 3. SEED: THE FLEET AS IT STANDS
-- ---------------------------------------------------------------------------
-- The ten machines the OEE section reports on today, with the own/hired split
-- it already uses. This is fact, not plan -- it is the fleet, and it is safe
-- to run as it stands.
INSERT INTO minehub.oee_equip_master (equipment_name, category, status) VALUES
    ('TATA-470(7)',  'OWN',   'ACTIVE'),
    ('TATA-470(2)',  'OWN',   'ACTIVE'),
    ('TATA-370(5)',  'OWN',   'ACTIVE'),
    ('TATA-370(4)',  'OWN',   'ACTIVE'),
    ('TATA-220(8)',  'OWN',   'ACTIVE'),
    ('TATA-350(1)',  'HIRED', 'ACTIVE'),
    ('TATA-350(2)',  'HIRED', 'ACTIVE'),
    ('SANY-2',       'HIRED', 'ACTIVE'),
    ('TATA-490',     'HIRED', 'ACTIVE'),
    ('TATA-210',     'HIRED', 'ACTIVE'),

    -- Held out, for the reasons given against `status` above. Listed rather
    -- than omitted so the fleet is complete and the exclusions are visible to
    -- whoever maintains it, instead of living in a code comment.
    ('EV 1',         'OWN',   'INACTIVE'),
    ('EV 2',         'OWN',   'INACTIVE'),
    ('TATA-370(6)',  'OWN',   'INACTIVE')
ON CONFLICT (equipment_name) DO NOTHING;


-- ---------------------------------------------------------------------------
-- 4. OPTIONAL SEED: CONTINUITY FOR THE MONTHS ALREADY ON SCREEN
-- ---------------------------------------------------------------------------
-- COMMENTED OUT ON PURPOSE. Everything above is fact; this is a plan, and the
-- mine never entered it -- it is what the hardcoded lists did until now, for
-- the five own machines only. Running it makes the LCM read exactly as it
-- does today for October and keeps the page populated until the mine enters a
-- month of its own. Leaving it out means the LCM reports that no plan has been
-- entered, which is also a true statement.
--
-- The five hired machines are deliberately absent from it: the code never
-- assigned them, so there is no past assignment to reproduce. The mine must
-- assign those itself.
--
-- Change the month and the entry id before running.
--
-- INSERT INTO minehub.oee_equip_exc_plan
--        (plan_month, equipment_name, material_type, entry_id) VALUES
--     (DATE '2026-10-01', 'TATA-470(7)', 'ORE', 'SEED'),
--     (DATE '2026-10-01', 'TATA-470(2)', 'ORE', 'SEED'),
--     (DATE '2026-10-01', 'TATA-370(5)', 'OB',  'SEED'),
--     (DATE '2026-10-01', 'TATA-370(4)', 'OB',  'SEED'),
--     (DATE '2026-10-01', 'TATA-220(8)', 'OB',  'SEED')
-- ON CONFLICT (plan_month, equipment_name) DO NOTHING;


-- ---------------------------------------------------------------------------
-- 5. THE REVISION TRAIL
-- ---------------------------------------------------------------------------
-- The plan is editable: a mine that reassigns a machine mid-month must be able
-- to correct what it entered. Correcting it used to mean the old answer ceased
-- to exist -- save replaced the month -- and that is the thing this table
-- fixes. Every ADD, CHANGE and REMOVE is written here with BOTH values, so
-- "what did the plan say when that LCM was signed off" has an answer.
--
-- WHY A SEPARATE TABLE RATHER THAN VERSIONED ROWS IN THE PLAN ITSELF. The plan
-- table carries UNIQUE (plan_month, equipment_name), and the whole calculation
-- rests on it: a machine appearing twice in a month would have its hours
-- counted into both buckets, inflating both denominators with nothing on
-- screen to show it. Keeping versions in that table means dropping that
-- constraint and filtering on is_current in every read -- one forgotten filter
-- and the LCM double-counts. So the plan table stays exactly one current row
-- per machine per month, and the past lives here, where no reader of the plan
-- can trip over it.
--
-- NO FOREIGN KEY, AND THAT IS DELIBERATE. This is a record of what happened.
-- It must stay readable if a machine is later renamed or retired from the
-- master; a constraint that could reject or cascade into history would be a
-- constraint that edits the past.
CREATE TABLE IF NOT EXISTS minehub.oee_equip_exc_plan_hist (
    id              bigserial    PRIMARY KEY,

    -- The month whose plan changed, and the machine within it. Together with
    -- entry_date these order the full story of one machine's assignment.
    plan_month      date         NOT NULL
                    CHECK (EXTRACT(DAY FROM plan_month) = 1),
    equipment_name  varchar(60)  NOT NULL,

    -- ADDED    nothing was stored for this machine, now there is
    -- CHANGED  it was ORE and is now OB, or the reverse
    -- REMOVED  it had an assignment and no longer does
    action          varchar(8)   NOT NULL
                    CHECK (action IN ('ADDED', 'CHANGED', 'REMOVED')),

    -- BOTH SIDES OF THE EDIT. old_material is what the LCM was using until
    -- this moment; new_material is what it uses after. Storing only the new
    -- value would make the trail unreadable backwards, which is the direction
    -- anybody auditing a published figure reads it in.
    old_material    varchar(3)   CHECK (old_material IN ('ORE', 'OB')),
    new_material    varchar(3)   CHECK (new_material IN ('ORE', 'OB')),

    -- Which revision of this month's plan produced the change: 1 is the
    -- original entry, 2 the first correction. Shared by every row written in
    -- the same save, so one save reads as one event rather than as five.
    revision        integer      NOT NULL CHECK (revision >= 1),

    entry_id        varchar(32)  NOT NULL,
    entry_date      timestamptz  NOT NULL DEFAULT now(),

    -- A row that records no change is noise in an audit trail.
    CHECK (old_material IS DISTINCT FROM new_material),
    -- Each action implies exactly which side is filled in. Without this a
    -- REMOVED row could carry a new_material and silently read as a change.
    CHECK (
        (action = 'ADDED'   AND old_material IS NULL     AND new_material IS NOT NULL) OR
        (action = 'CHANGED' AND old_material IS NOT NULL AND new_material IS NOT NULL) OR
        (action = 'REMOVED' AND old_material IS NOT NULL AND new_material IS NULL)
    )
);

-- The trail is read one month at a time, newest first.
CREATE INDEX IF NOT EXISTS oee_equip_exc_plan_hist_month_idx
    ON minehub.oee_equip_exc_plan_hist (plan_month, entry_date DESC);
-- And occasionally one machine across every month, for "when did this machine
-- move between ore and overburden".
CREATE INDEX IF NOT EXISTS oee_equip_exc_plan_hist_equip_idx
    ON minehub.oee_equip_exc_plan_hist (equipment_name, plan_month);

COMMENT ON TABLE minehub.oee_equip_exc_plan_hist IS
    'Every edit to the monthly excavation plan, with the value before and '
    'after. The plan table holds only the current answer.';


-- ---------------------------------------------------------------------------
-- 6. WHICH REVISION THE CURRENT ROW BELONGS TO
-- ---------------------------------------------------------------------------
-- So a row can say "entered on the 1st, unchanged since" or "changed on the
-- 14th, revision 3" without reading the history table first. 1 is the original
-- entry.
--
-- IT COUNTS THE MONTH'S SUBMISSIONS AND RECORDS THE LAST ONE THAT TOUCHED
-- THIS ROW. The month's own revision is MAX(revision) across its rows; a row
-- still showing 1 after three submissions is one nobody has changed since the
-- original entry, which is worth being able to see. A save that changes
-- nothing does not advance it -- pressing Save twice is not a revision.
ALTER TABLE minehub.oee_equip_exc_plan
    ADD COLUMN IF NOT EXISTS revision integer NOT NULL DEFAULT 1
    CHECK (revision >= 1);

COMMENT ON COLUMN minehub.oee_equip_exc_plan.revision IS
    'The submission of this month''s plan that last set this row; 1 = original. '
    'The month''s revision is MAX(revision) over its rows.';
