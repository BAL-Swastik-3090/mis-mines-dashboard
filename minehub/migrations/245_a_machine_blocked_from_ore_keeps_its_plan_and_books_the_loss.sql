-- 245  A machine blocked from ore keeps its plan, and books the loss
--
-- THE PROBLEM THIS EXISTS FOR. When mining restriction stops ore at the face,
-- the mine puts the ore-earmarked excavator onto OB rather than leave it
-- standing. The Daily Shift Report cannot express that. Its identity is
--
--     shift hours - run hours = deviation = the sum of the loss heads
--
-- so loss hours are NON-RUNNING time by definition, and daily_shift_report.py
-- refuses loss hours longer than the shift. A machine that ran all shift on OB
-- has zero deviation and therefore zero loss hours. There is no field in which
-- a supervisor could say "it ran, but on the wrong material", and no amount of
-- entry discipline will produce one.
--
-- WHAT THAT COSTS. lcm.py allocates the ore deviation across the heads
-- pro-rata on booked hours (ore_factor = ore_dev / tot_ore_hrs). A shortfall
-- that nothing is booked against does not vanish -- it is spread over the
-- heads that DID book hours. Measured on live data: in November 2026 the two
-- ore-earmarked excavators spent 239 hours on OB-only shifts against 139 on
-- ore, and 4.5 hours reached MINING RESTRICTION. In December, none did. The
-- restriction's share landed instead on tiffin, late start and breakdown --
-- and 30 of the 44 dated heads are Controllable, while mining restriction is
-- Non Controllable. The mine's own KAMs are rated down for a loss nobody at
-- the mine controls.
--
-- WHY NOT JUST REASSIGN THE MACHINE TO OB IN oee_equip_exc_plan. Because it
-- deletes the loss instead of recording it, and inflates everything else on
-- the way out. The ore deviation is tonnage -- the ore still was not dug, so
-- it does not shrink. Only the denominator shrinks, so ore_factor RISES and
-- every surviving ore head is overstated; lcm.py already documents this
-- mechanism for machines missing from the plan ("200 OB hours missing takes
-- the factor from 5.5627 to 6.2584 CuM/hr and overstates every OB head by
-- 12.5%, with nothing on screen to say so"). Mining restriction meanwhile
-- gets nothing at all, because the machine is no longer an ore machine. And
-- plan_month has no day grain, so the edit rewrites the whole month including
-- the days the machine really was on ore.
--
-- The plan is a statement of INTENT -- what the mine meant to dig. Plan versus
-- actual only works while the plan stays the plan.
--
-- WHAT THIS TABLE SAYS INSTEAD. The machine stays assigned to ORE. Alongside
-- that, a dated window records that it is working OB, and WHY -- the reason
-- chosen from dsr_loss_column, the same heads the shift report already uses.
-- The LCM keeps the machine in the ore group (so no factor moves), and adds
-- the hours to the named head. Controllability and owner come from
-- lcm_loss_head_setting as dated, exactly as for every other head, so this
-- generalises to all 25 reasons and follows any later reclassification.
--
-- WHY THE REASON IS A COLUMN AND NOT A CONSTANT. The first cut of this design
-- inferred the reason -- diverted, therefore mining restriction. That is true
-- today and will not stay true: face preparation, IMFA blasting and rain stop
-- ore at the face just as surely. A hardcoded cause would move the
-- misattribution rather than end it, and in a year nobody would remember the
-- assumption was there.
--
-- WHY THE HOURS ARE NOT STORED HERE. This table declares the window and the
-- reason. The hours come from the Daily Shift Report at read time -- only the
-- shifts inside the window where the machine actually moved OB and no ore are
-- charged. A day inside the window when it did dig ore costs nothing. The
-- declaration says what was intended; the shift report remains the evidence,
-- and the two disagreeing is a fact worth seeing rather than one to paper over.
--
-- WHY to_date IS NULLABLE. A restriction is open-ended while it lasts. NULL
-- means still in force, and the window is closed when it lifts.
--
-- WHY THE EXCLUSION CONSTRAINT. Two overlapping windows for one machine would
-- charge its hours to two heads at once and quietly double the loss. btree_gist
-- is already installed on this database, so the overlap is refused rather than
-- left to the service to remember.
--
-- WHY A HISTORY TABLE. The same reason oee_equip_exc_plan has one: the LCM is
-- published. A diversion signed off on the 10th and corrected on the 20th
-- otherwise leaves no way to explain the first figure from the database, and
-- the two readings look like a bug.
--
-- NO NEW PERMISSION CODES. This is the Equipment Excavation Plan screen, which
-- is already governed by oeemaster.view / oeemaster.edit.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

CREATE TABLE IF NOT EXISTS equipment_diversion (
    diversion_id     bigserial    PRIMARY KEY,
    equipment_name   varchar(120) NOT NULL,
    nominal_material varchar(3)   NOT NULL,
    worked_material  varchar(3)   NOT NULL,
    reason_column    varchar(60)  NOT NULL,
    from_date        date         NOT NULL,
    to_date          date,
    remark           text,
    entry_id         varchar(120) NOT NULL,
    entry_date       timestamptz  NOT NULL DEFAULT now(),
    updated_at       timestamptz  NOT NULL DEFAULT now(),
    updated_by       varchar(120),
    revision         integer      NOT NULL DEFAULT 1,
    CONSTRAINT chk_equipment_diversion_nominal
        CHECK (nominal_material IN ('ORE', 'OB')),
    CONSTRAINT chk_equipment_diversion_worked
        CHECK (worked_material IN ('ORE', 'OB')),
    CONSTRAINT chk_equipment_diversion_differ
        CHECK (nominal_material <> worked_material),
    CONSTRAINT chk_equipment_diversion_window
        CHECK (to_date IS NULL OR to_date >= from_date),
    CONSTRAINT chk_equipment_diversion_revision
        CHECK (revision >= 1),
    CONSTRAINT fk_equipment_diversion_reason
        FOREIGN KEY (reason_column) REFERENCES dsr_loss_column (column_code)
);

-- One machine cannot be diverted two ways at once.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'excl_equipment_diversion_overlap') THEN
        ALTER TABLE equipment_diversion
          ADD CONSTRAINT excl_equipment_diversion_overlap
          EXCLUDE USING gist (
              equipment_name WITH =,
              daterange(from_date, COALESCE(to_date, 'infinity'::date), '[]') WITH &&
          );
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_equipment_diversion_window
    ON equipment_diversion (from_date, to_date);
CREATE INDEX IF NOT EXISTS ix_equipment_diversion_machine
    ON equipment_diversion (equipment_name, from_date);
CREATE INDEX IF NOT EXISTS ix_equipment_diversion_reason
    ON equipment_diversion (reason_column);

CREATE TABLE IF NOT EXISTS equipment_diversion_hist (
    hist_id          bigserial    PRIMARY KEY,
    diversion_id     bigint       NOT NULL,
    action           varchar(8)   NOT NULL,
    equipment_name   varchar(120) NOT NULL,
    old_reason       varchar(60),
    new_reason       varchar(60),
    old_from_date    date,
    new_from_date    date,
    old_to_date      date,
    new_to_date      date,
    revision         integer      NOT NULL,
    entry_id         varchar(120) NOT NULL,
    entry_date       timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT chk_equipment_diversion_hist_action
        CHECK (action IN ('ADD', 'CHANGE', 'REMOVE'))
);

CREATE INDEX IF NOT EXISTS ix_equipment_diversion_hist_id
    ON equipment_diversion_hist (diversion_id, entry_date);

GRANT SELECT, INSERT, UPDATE, DELETE ON equipment_diversion      TO mines_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON equipment_diversion_hist TO mines_app;
GRANT USAGE, SELECT ON SEQUENCE equipment_diversion_diversion_id_seq    TO mines_app;
GRANT USAGE, SELECT ON SEQUENCE equipment_diversion_hist_hist_id_seq    TO mines_app;
