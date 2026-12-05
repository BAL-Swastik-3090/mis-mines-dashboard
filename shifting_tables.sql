-- Shifting: the monthly plan, and the day's actual.
--
-- RUN THIS ON THE MINEHUB POSTGRES (the corpappdb server), not on balcorpdb.
-- It is deliberately not a numbered migration: schema changes on this project
-- are applied straight to production and are not committed.
--
-- WHAT THEY HOLD. Three movements the mine plans and reports daily, all in
-- CuM: LG Shifting, Tailings Shifting and Other Rehandling. The plan arrives
-- as one Excel a month (a row per day, a column per material) and the actual
-- is typed a day at a time against it.
--
-- WHY HERE AND NOT IN MYSQL. Both are the mine's own data, entered through
-- this application, so they belong with the rest of it in minehub -- the same
-- reasoning as desilting_plan and oee_equip_exc_plan. Nothing joins them to
-- the SAP feed in SQL.


-- ---------------------------------------------------------------------------
-- 0. THE MATERIALS
-- ---------------------------------------------------------------------------
-- Stored as CODES, not as the words on the spreadsheet. The upload file says
-- "Tailings Shifting" and the entry form says "Tailing Shifting"; the two
-- would never join if either spelling were the key. The code is the key, the
-- label is for display, and the sheet's headings are matched to the code when
-- the file is read.
--
-- A CHECK rather than a master table: there are three, they are named in the
-- mine's own form, and a fourth would be a decision rather than a data entry.
-- If that changes, this becomes minehub.shifting_material and both foreign
-- keys move to it.
--
--     LG           LG Shifting
--     TAILINGS     Tailings Shifting
--     REHANDLING   Other Rehandling / Rehandling (others)


-- ---------------------------------------------------------------------------
-- 1. THE PLAN
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS minehub.shifting_plan (
    id            bigserial     PRIMARY KEY,

    -- ONE ROW PER DAY PER MATERIAL. The file is uploaded a month at a time,
    -- but it carries a figure for each day and they are not all equal --
    -- Tailings reads 126 CuM most days and 96 every Wednesday. Storing a
    -- monthly total would lose that, and the actual is reported per day, so
    -- plan and actual must share the same grain to be comparable at all.
    plan_date     date          NOT NULL,

    material      varchar(12)   NOT NULL
                  CHECK (material IN ('LG', 'TAILINGS', 'REHANDLING')),

    -- CuM, every material, as the mine confirmed.
    --
    -- FOUR DECIMALS, DELIBERATELY. The sheet's figures are a monthly target
    -- divided across the days: LG is 3,500 / 30 = 116.6666..., and the cell is
    -- merely FORMATTED as 117. Rounding on the way in would make the month
    -- 3,510 instead of 3,500. The full value is stored and the screen rounds.
    qty_cum       numeric(14,4) NOT NULL CHECK (qty_cum >= 0),

    -- WHICH UPLOAD SET THIS ROW. 1 is the first upload of the month; a
    -- re-upload that changes a day advances only the rows it changes, so a
    -- row still reading 1 is one no revision has touched. The month's own
    -- revision is MAX(revision) over its rows.
    revision      integer       NOT NULL DEFAULT 1 CHECK (revision >= 1),

    -- Who first created this row, and when.
    entry_id      varchar(32)   NOT NULL,
    entry_date    timestamptz   NOT NULL DEFAULT now(),

    -- Who last changed it, and when -- NULL until the first change, so the
    -- original entry date is never overwritten by a re-upload. This is the
    -- "date of change" the mine asked to keep.
    updated_id    varchar(32),
    updated_date  timestamptz,
    CHECK ((updated_id IS NULL) = (updated_date IS NULL)),

    -- ONE PLAN PER MATERIAL PER DAY. Without this a re-upload could leave the
    -- old row beside the new one and every reader would silently double the
    -- day's target.
    UNIQUE (plan_date, material)
);

COMMENT ON TABLE  minehub.shifting_plan IS
    'Day-wise CuM plan for LG / Tailings / Other Rehandling, uploaded one '
    'month at a time via "Enter Shifting Plan".';
COMMENT ON COLUMN minehub.shifting_plan.qty_cum IS
    'CuM. Full precision: the sheet shows whole numbers but stores 116.6667';
COMMENT ON COLUMN minehub.shifting_plan.updated_date IS
    'When a re-upload last changed this row; NULL if never changed';


-- ---------------------------------------------------------------------------
-- 2. THE ACTUAL
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS minehub.shifting_actual (
    id            bigserial     PRIMARY KEY,

    -- The day the work was done, not the day it was typed -- entry_date holds
    -- the second. The mine reports in arrears, so the two differ routinely.
    actual_date   date          NOT NULL,

    material      varchar(12)   NOT NULL
                  CHECK (material IN ('LG', 'TAILINGS', 'REHANDLING')),

    qty_cum       numeric(14,4) NOT NULL CHECK (qty_cum >= 0),

    -- Which submission of this day set this row; 1 is the original entry.
    revision      integer       NOT NULL DEFAULT 1 CHECK (revision >= 1),

    entry_id      varchar(32)   NOT NULL,
    entry_date    timestamptz   NOT NULL DEFAULT now(),
    updated_id    varchar(32),
    updated_date  timestamptz,
    CHECK ((updated_id IS NULL) = (updated_date IS NULL)),

    UNIQUE (actual_date, material)
);

COMMENT ON TABLE  minehub.shifting_actual IS
    'Day-wise CuM actual for LG / Tailings / Other Rehandling, typed via '
    '"Enter Shifting Actual". Editable; every edit is kept in _hist.';
COMMENT ON COLUMN minehub.shifting_actual.updated_date IS
    'When this figure was last edited; NULL if never edited';


-- ---------------------------------------------------------------------------
-- 3. THE REVISION TRAIL, FOR BOTH
-- ---------------------------------------------------------------------------
-- The mine asked for two things that are the same requirement: the actual must
-- be editable, and a re-uploaded plan must keep what it replaced. Neither is
-- satisfied by a timestamp alone -- knowing a figure changed on the 14th does
-- not say what it changed FROM, which is the only question anybody brings to
-- an audit trail. So both values are kept, for every edit.
--
-- WHY SEPARATE TABLES RATHER THAN VERSIONED ROWS. Both live tables carry a
-- UNIQUE on (date, material) and every reader depends on it: a second row for
-- one day would double that day's figure with nothing on screen to show it.
-- Keeping versions in place means dropping that constraint and filtering on
-- is_current in every query -- one forgotten filter and the totals are wrong.
-- The present stays in the table above, the past lives here.
--
-- NO FOREIGN KEY, DELIBERATELY: this is a record of what happened and must
-- survive the deletion of the row it describes.

CREATE TABLE IF NOT EXISTS minehub.shifting_plan_hist (
    id            bigserial     PRIMARY KEY,
    plan_date     date          NOT NULL,
    material      varchar(12)   NOT NULL,

    -- ADDED    the upload introduced a day/material that was not there
    -- CHANGED  the figure moved; both values are below
    -- REMOVED  a re-upload no longer carries this day/material
    action        varchar(8)    NOT NULL
                  CHECK (action IN ('ADDED', 'CHANGED', 'REMOVED')),

    old_qty_cum   numeric(14,4),
    new_qty_cum   numeric(14,4),

    -- Shared by every row written by one upload, so a re-upload reads as a
    -- single event rather than as thirty unrelated edits.
    revision      integer       NOT NULL CHECK (revision >= 1),

    entry_id      varchar(32)   NOT NULL,
    entry_date    timestamptz   NOT NULL DEFAULT now(),

    -- A row recording no change is noise in an audit trail.
    CHECK (old_qty_cum IS DISTINCT FROM new_qty_cum),
    -- Each action implies which side is filled in; without this a REMOVED row
    -- could carry a new value and read as a change.
    CHECK (
        (action = 'ADDED'   AND old_qty_cum IS NULL     AND new_qty_cum IS NOT NULL) OR
        (action = 'CHANGED' AND old_qty_cum IS NOT NULL AND new_qty_cum IS NOT NULL) OR
        (action = 'REMOVED' AND old_qty_cum IS NOT NULL AND new_qty_cum IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS minehub.shifting_actual_hist (
    id            bigserial     PRIMARY KEY,
    actual_date   date          NOT NULL,
    material      varchar(12)   NOT NULL,
    action        varchar(8)    NOT NULL
                  CHECK (action IN ('ADDED', 'CHANGED', 'REMOVED')),
    old_qty_cum   numeric(14,4),
    new_qty_cum   numeric(14,4),
    revision      integer       NOT NULL CHECK (revision >= 1),
    entry_id      varchar(32)   NOT NULL,
    entry_date    timestamptz   NOT NULL DEFAULT now(),
    CHECK (old_qty_cum IS DISTINCT FROM new_qty_cum),
    CHECK (
        (action = 'ADDED'   AND old_qty_cum IS NULL     AND new_qty_cum IS NOT NULL) OR
        (action = 'CHANGED' AND old_qty_cum IS NOT NULL AND new_qty_cum IS NOT NULL) OR
        (action = 'REMOVED' AND old_qty_cum IS NOT NULL AND new_qty_cum IS NULL)
    )
);

COMMENT ON TABLE minehub.shifting_plan_hist IS
    'Every change a re-upload made to the shifting plan, with the value '
    'before and after.';
COMMENT ON TABLE minehub.shifting_actual_hist IS
    'Every edit to a shifting actual, with the value before and after.';


-- ---------------------------------------------------------------------------
-- 4. INDEXES
-- ---------------------------------------------------------------------------
-- Both live tables are read a month at a time. The UNIQUE constraints above
-- already index (date, material) with the date leading, which serves a
-- BETWEEN over a month, so no further index is needed on them.
--
-- The trails are read newest-first for one month, and occasionally for one
-- material across months.
CREATE INDEX IF NOT EXISTS shifting_plan_hist_date_idx
    ON minehub.shifting_plan_hist (plan_date, entry_date DESC);
CREATE INDEX IF NOT EXISTS shifting_plan_hist_material_idx
    ON minehub.shifting_plan_hist (material, plan_date);
CREATE INDEX IF NOT EXISTS shifting_actual_hist_date_idx
    ON minehub.shifting_actual_hist (actual_date, entry_date DESC);
CREATE INDEX IF NOT EXISTS shifting_actual_hist_material_idx
    ON minehub.shifting_actual_hist (material, actual_date);
