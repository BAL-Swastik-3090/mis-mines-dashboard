-- The mine's day-wise de-silting plan.
--
-- RUN THIS ON THE MINEHUB POSTGRES (the corpappdb server), not on balcorpdb.
-- It is deliberately not a numbered migration: schema changes on this project
-- are applied straight to production and are not committed.
--
-- WHY IT IS HERE AND NOT IN MYSQL. De-silting's ACTUAL comes from IMOS in
-- balcorpdb (mines_day_wise_excavation, Variant '4'). Its plan is the mine's
-- own figure, entered through this application, so it belongs with the rest of
-- the application's data in minehub. The consequence is that plan and actual
-- CANNOT be joined in SQL -- the services read the plan as a {date: CuM} map
-- and match it in Python, which is written up in services/desilting_plan.py.

CREATE TABLE IF NOT EXISTS minehub.desilting_plan (
    -- ONE ROW PER DAY, and the date is the key. The mine's sheet is a month of
    -- days with no split by location, face or shift -- unlike the overburden
    -- plan, which is one row per shift x location x face and has to be summed.
    -- A day cannot hold two plans, and making the date the primary key is what
    -- makes a re-upload an UPDATE rather than a second row nobody notices.
    plan_date    date           PRIMARY KEY,

    -- CuM, to three decimals, matching the unit the actual is reported in.
    -- Three decimals because the sheet divides a monthly target by the days in
    -- the month -- 20,000 / 31 = 645.1612903225806 -- and rounding to whole
    -- CuM would stop the days footing to the sheet's own Total row.
    plan_qty     numeric(13,3)  NOT NULL CHECK (plan_qty >= 0),

    -- WHO FIRST ENTERED THIS DAY'S PLAN, and when. Not touched by a later
    -- re-upload: these two say who put the plan in, and the pair below say who
    -- last revised it. Collapsing them into one would lose the first author
    -- the moment anybody corrected a figure.
    entry_id     varchar(32)    NOT NULL,
    created_at   timestamptz    NOT NULL DEFAULT now(),

    -- WHO REVISED IT, and the date of modification the mine asked for. NULL on
    -- a day that has never been changed -- which is the honest answer, and
    -- distinguishable from a day revised by the same person who entered it.
    modified_by  varchar(32),
    modified_at  timestamptz
);

COMMENT ON TABLE  minehub.desilting_plan IS
    'Day-wise de-silting plan in CuM, uploaded a month at a time from the '
    'mine''s spreadsheet via "Enter Desilting Plan". Actual is in balcorpdb.';
COMMENT ON COLUMN minehub.desilting_plan.plan_qty IS 'CuM planned for the day';
COMMENT ON COLUMN minehub.desilting_plan.entry_id IS
    'Employee ID that first stored this day''s plan';
COMMENT ON COLUMN minehub.desilting_plan.modified_at IS
    'When this day''s figure was last changed by a re-upload; NULL if never';

-- No further index. Every read is a BETWEEN over plan_date and the primary
-- key already serves it; a month is 31 rows and a year 365.
