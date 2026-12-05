-- Daily dewatering: one row per day, and a log of every edit.
--
-- RUN THIS ON THE MINEHUB POSTGRES (the corpappdb server), not on balcorpdb.
-- It is deliberately not a numbered migration: schema changes on this project
-- are applied straight to production and are not committed.
--
-- THE SHEET IS THE SPECIFICATION. "Daily Dashboard Dewatering", the October
-- 2026 columns, which the mine confirmed as the correct form of the formulas.
-- Twenty-one figures are typed and six fall out of them:
--
--     Rain Water      = Rain fall mm   x rain factor (280 M3 per mm)
--     PLAN Disposal   = PLAN Pump Hr   x Adjusted Pump Capacity
--     ACTUAL Disposal = ACTUAL Pump Hr x Adjusted Pump Capacity
--     Variance        = ACTUAL Disposal - PLAN Disposal
--     Day Closing     = Opening + Seepage + Rain Water - ACTUAL Disposal
--     Plan Compliance = ACTUAL Pump Hr / PLAN Pump Hr
--     Opening Stock   = the previous day's Day Closing
--
-- ONE ROW PER DAY, NOT ONE ROW PER KPI. Opening stock is the previous day's
-- closing, so the chain is a self-join on one row rather than a correlated
-- lookup across twenty-seven; the PRIMARY KEY on the date makes a duplicated
-- day impossible; numbers keep numeric types and the reason texts keep text;
-- and a day cannot exist half-entered with some KPIs present and others not.
--
-- WHY THE CAPACITY AND THE RAIN FACTOR ARE COLUMNS, NOT CONSTANTS. Both have
-- already changed in the mine's own sheet -- the capacity reads 250 in October
-- 2025 and 300 in October 2026, and the rain factor moved from 300 to 280 --
-- and a figure that has changed once will change again. Holding them as data
-- means a new value is an entry, not a schema change, and every past day keeps
-- the factor it was actually calculated with.


-- ---------------------------------------------------------------------------
-- 1. THE DAY
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS minehub.dewatering_daily_data (
    -- THE DAY IS THE KEY. Named data_date because entry_date below is when it
    -- was typed, and the mine types in arrears -- the two are routinely
    -- different days and collapsing them would silently misdate the chain.
    data_date                date          PRIMARY KEY,

    -- ── typed: water management ────────────────────────────────────────
    rainfall_mm              numeric(10,3) CHECK (rainfall_mm >= 0),

    -- The sheet's "Adjusted Pump Capacity". Both disposals are derived from
    -- it, so a wrong value here moves four other figures.
    pump_capacity_m3_hr      numeric(10,3) CHECK (pump_capacity_m3_hr >= 0),

    -- M3 of water per mm of rain. The sheet hardcodes it into the formula and
    -- has already changed it once; here it travels with the day, so a day
    -- recomputed next year still uses the factor it was filed under.
    rain_factor_m3_per_mm    numeric(10,3) NOT NULL DEFAULT 280
                             CHECK (rain_factor_m3_per_mm >= 0),

    -- Carried from the previous day's closing stock by the application, and
    -- editable: the chain has to be startable somewhere, and a day the mine
    -- re-measures after a survey must be able to override it.
    opening_stock_m3         numeric(14,3),
    seepage_m3               numeric(14,3) CHECK (seepage_m3 >= 0),
    plan_pump_hr             numeric(8,2)  CHECK (plan_pump_hr  >= 0),
    actual_pump_hr           numeric(8,2)  CHECK (actual_pump_hr >= 0),

    -- ── derived, AND THE DATABASE DOES THE ARITHMETIC ──────────────────
    -- GENERATED ALWAYS means an inconsistent row cannot be stored, by anyone,
    -- through any route -- not the screen, not a script, not a hand-written
    -- UPDATE. The old dewatering table stored its derived values as ordinary
    -- columns and they had already drifted from their own inputs by 0.02 M3.
    -- Here that is unrepresentable rather than merely unlikely.
    --
    -- NULL propagates on purpose: a day missing its capacity has no disposal
    -- figure, and a zero would read as "nothing was pumped".
    -- TYPED, not generated. The mine's sheet carries "Add Day Rain Water"
    -- as a literal on more than half its days, and computing it from
    -- millimetres got 1-4 October 2025 wrong by 0.1 M3 each. The form fills
    -- it from rainfall x factor; the figure may be typed over. Migration 108
    -- made this change on a database already built from the old shape.
    rain_water_m3            numeric(14,3) CHECK (rain_water_m3 >= 0),

    plan_disposal_m3         numeric(14,3)
                             GENERATED ALWAYS AS
                             (plan_pump_hr * pump_capacity_m3_hr) STORED,

    actual_disposal_m3       numeric(14,3)
                             GENERATED ALWAYS AS
                             (actual_pump_hr * pump_capacity_m3_hr) STORED,

    variance_m3              numeric(14,3)
                             GENERATED ALWAYS AS
                             (actual_pump_hr * pump_capacity_m3_hr
                              - plan_pump_hr * pump_capacity_m3_hr) STORED,

    closing_stock_m3         numeric(14,3)
                             GENERATED ALWAYS AS
                             (opening_stock_m3
                              + seepage_m3
                              + rain_water_m3
                              - actual_pump_hr * pump_capacity_m3_hr) STORED,

    -- NULLIF guards the division: a day planned at nought has no compliance
    -- figure, which is not the same as zero per cent.
    plan_compliance_pct      numeric(9,3)
                             GENERATED ALWAYS AS
                             (actual_pump_hr / NULLIF(plan_pump_hr, 0) * 100)
                             STORED,

    -- ── typed: pond levels ─────────────────────────────────────────────
    west_water_level_mrl     numeric(8,2),
    west_silt_level_mrl      numeric(8,2),
    east_water_level_mrl     numeric(8,2),
    east_silt_level_mrl      numeric(8,2),
    dewatering_reason        text,

    -- ── typed: slurry ──────────────────────────────────────────────────
    slurry_pump_east_1_hr    numeric(8,2)  CHECK (slurry_pump_east_1_hr >= 0),
    slurry_pump_west_1_hr    numeric(8,2)  CHECK (slurry_pump_west_1_hr >= 0),
    east_pit_water_level_mrl numeric(8,2),
    slurry_challenges        text,

    -- ── typed: silt / eddy ─────────────────────────────────────────────
    -- EDDY Day and the two discharge totals are TYPED, not derived. The
    -- sheet has no formula behind any of them in any column, and the mine
    -- confirmed they stay typed -- deriving Day as A+B would be this
    -- application inventing a rule the mine has never applied.
    eddy_a_shift_min         numeric(8,2)  CHECK (eddy_a_shift_min >= 0),
    eddy_b_shift_min         numeric(8,2)  CHECK (eddy_b_shift_min >= 0),
    eddy_day_min             numeric(8,2)  CHECK (eddy_day_min >= 0),
    eddy_discharge_m3        numeric(14,3) CHECK (eddy_discharge_m3 >= 0),
    total_slurry_discharge_m3 numeric(14,3)
                             CHECK (total_slurry_discharge_m3 >= 0),
    eddy_challenges          text,

    -- ── who, and when ──────────────────────────────────────────────────
    -- entry_id is the employee id of whoever was signed in; entry_date is
    -- when the day was first stored and is never overwritten. updated_* hold
    -- the last edit, NULL until there has been one.
    revision                 integer       NOT NULL DEFAULT 1
                             CHECK (revision >= 1),
    entry_id                 varchar(32)   NOT NULL,
    entry_date               timestamptz   NOT NULL DEFAULT now(),
    updated_id               varchar(32),
    updated_date             timestamptz,
    CHECK ((updated_id IS NULL) = (updated_date IS NULL))
);

COMMENT ON TABLE minehub.dewatering_daily_data IS
    'One row per day of the mine''s dewatering sheet. The six derived columns '
    'are GENERATED, so a stored row can never disagree with its own inputs.';
COMMENT ON COLUMN minehub.dewatering_daily_data.data_date IS
    'The day the readings describe, not the day they were typed';
COMMENT ON COLUMN minehub.dewatering_daily_data.opening_stock_m3 IS
    'Carried from the previous day''s closing stock; editable';
COMMENT ON COLUMN minehub.dewatering_daily_data.rain_factor_m3_per_mm IS
    'M3 of water per mm of rain. 280 in October 2026; was 300 earlier';


-- ---------------------------------------------------------------------------
-- 2. THE EDIT LOG
-- ---------------------------------------------------------------------------
-- FIELD BY FIELD, WITH BOTH VALUES. A day's row says what the figures are now
-- and updated_date says when they last moved; neither says what they moved
-- FROM, which is the only question anybody brings to a log. One row here per
-- field that actually changed.
--
-- IT ALSO RECORDS THE DAYS NOBODY EDITED. Opening stock chains, so correcting
-- one day's pump hours moves the closing stock of every day after it. Those
-- days are rewritten by the application and logged here as CHAINED, which is
-- how somebody reading a figure that moved without being touched finds out
-- why.
--
-- NO FOREIGN KEY, DELIBERATELY: a log must survive the deletion of the row it
-- describes.
CREATE TABLE IF NOT EXISTS minehub.dewatering_history_log (
    id            bigserial    PRIMARY KEY,

    data_date     date         NOT NULL,

    -- The column that changed, exactly as it is named in the table above.
    field         varchar(40)  NOT NULL,

    -- ADDED    the day, or this figure, was not there before
    -- CHANGED  the figure moved; both values are below
    -- REMOVED  the figure was cleared
    -- CHAINED  nobody touched this day -- an earlier day's edit moved its
    --          opening stock, and everything downstream of it
    action        varchar(8)   NOT NULL
                  CHECK (action IN ('ADDED', 'CHANGED', 'REMOVED', 'CHAINED')),

    -- Held as text so one log covers the numeric fields and the reason texts
    -- without a column per type. Nothing reads these back as numbers; they
    -- are read by people.
    old_value     text,
    new_value     text,

    -- Shared by every row written in one save, so an edit touching six fields
    -- and re-chaining twelve days reads as one event rather than eighteen.
    revision      integer      NOT NULL CHECK (revision >= 1),

    entry_id      varchar(32)  NOT NULL,
    entry_date    timestamptz  NOT NULL DEFAULT now(),

    -- A log row recording no change is noise.
    CHECK (old_value IS DISTINCT FROM new_value)
);

COMMENT ON TABLE minehub.dewatering_history_log IS
    'Every change to minehub.dewatering_daily_data, field by field, with the '
    'value before and after. CHAINED marks a day moved by an earlier day''s edit.';

-- The log is read for one day, or for one field across days.
CREATE INDEX IF NOT EXISTS dewatering_history_log_date_idx
    ON minehub.dewatering_history_log (data_date, entry_date DESC);
CREATE INDEX IF NOT EXISTS dewatering_history_log_field_idx
    ON minehub.dewatering_history_log (field, data_date);
