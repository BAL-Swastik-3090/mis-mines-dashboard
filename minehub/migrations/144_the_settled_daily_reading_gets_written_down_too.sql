-- 144: the two Technoton daily tables, which nothing had declared.
--
-- Migration 099 recorded the three tables the Technoton feed writes minute by
-- minute. It did not record these two, because in November 2026 nothing in
-- this application read them. The Fuel Management rewire now does, and from
-- this branch onward so will Equipment, OEE, Why-Why, Insights, Live Tracking,
-- Telematics and Data Health. A table seven screens read is not a table whose
-- definition should exist only on one server.
--
-- ── WHAT THESE TABLES ARE ──────────────────────────────────────────────────
-- The feed carries the same reading twice. `technoton_man_utilization` and
-- `technoton_rest_equipment_utilization` hold one row per vehicle per MINUTE,
-- 1440 a day, whose figures accumulate as the day runs. These two hold one row
-- per vehicle per DAY: Technoton's own settled daily report, and the same
-- figure the retired MySQL copy stored.
--
-- That distinction is the whole reason both exist and the reason the rewire
-- reads these rather than rolling the minute rows up by hand. The raw stream
-- jitters near midnight as fuel moves in the tank -- MAN11 on 3 November 2026
-- swung 36.2 -> 45.1 -> 44.6 L across its last four minutes -- so the last
-- minute of a day is NOT the day's answer. The row here is.
--
-- AND IT IS NOT A ROLLUP OF THE MINUTE ROWS EITHER. It is a separate figure
-- the vendor sends, and on 3% of machine-days it does not match what the
-- minute stream reached. Measured over the full shared history on 3 December
-- 2026: 499 of 16,826 machine-days disagree with the retired MySQL copy, of
-- which 359 are a 0.00 here against a value there, nearly all in the feed's
-- first weeks in October 2025. Of the 140 real contests, about 95 are one
-- machine, BAL_Z AXIS 220-08, consistently lower here all year; 17 are a
-- single bad day, 14 October 2025; 44 are 11 and 17 November 2026, the two
-- partial days either side of the Technoton outage; and 3 are isolated.
--
-- WHERE THEY DISAGREE, THIS TABLE IS USUALLY THE BETTER FIGURE, and 17
-- November 2026 proves it: MySQL's rows for that day were written by a manual
-- catch-up at 11:16 and stop there, while these rows match the minute stream
-- to the end of the day. MAN57 reads 63.3 L in MySQL, 126.1 here, and 126.1
-- in the minute feed.
--
-- For days that are not one of those, the two agree exactly -- every fuel
-- figure for all 42 vehicles on 10 November 2026 is identical.
--
-- ── REPRODUCED AS THEY ARE, NOT AS THEY SHOULD BE ──────────────────────────
-- Same rule as 099. Three things below would be written differently today and
-- are left exactly as the live database has them, so that this file and the
-- server agree:
--
--   engine_hours, in_motion_engine_hours, idling_engine_hours and parkings are
--   `text` holding 'H:MM:SS'. Every reader parses them with
--   EXTRACT(EPOCH FROM NULLIF(col,'')::interval)/3600.
--
--   The numeric columns carry NO precision or scale, where the minute tables
--   declare numeric(12,2) and numeric(14,2). That difference is real and is
--   reproduced. Adding a scale here would silently round 4.6 million existing
--   values on any rebuilt environment and make the two environments disagree
--   in a way nobody would look for.
--
--   `id` is a nullable integer with no default -- an id carried over from the
--   source system, not this table's key. The key is (report_date,
--   vehicle_desc), which is what lets every reader drop the
--   MAX(row_id)/MAX(trip_date) self-join the MySQL queries all needed.
--
-- ── ONE THING THIS FILE CANNOT FIX ─────────────────────────────────────────
-- These tables are written by `sap_sync` against a FIXED ROSTER: 28 MAN
-- tippers and 14 other machines, a dense row per machine per day. A machine
-- the roster does not name gets no daily row even when the minute feed is
-- carrying it. `BAL_ATLAS Capco Drill 1` is the proof -- 16,433 minute rows
-- between 10 and 23 September 2026, and not one row here. Any screen that
-- lists the whole fleet off these tables will not see such a machine. That is
-- a property of the ingest, not of the schema, and it needs whoever owns the
-- feed; it is recorded here so the next person does not rediscover it.
--
-- Nothing here is new and nothing is altered. Both statements are
-- IF NOT EXISTS against the live definition. Run against corpappdb they do
-- nothing at all.

-- ── technoton_man_utilization_daily ────────────────────────────────────────
-- The MAN tippers' settled daily reading. Read by Fuel Management (overview,
-- trend, summary, per-vehicle history), Tipper OEE, Why-Why and Equipment.
CREATE TABLE IF NOT EXISTS technoton_man_utilization_daily (
    id                       integer,
    vehicle_desc             text NOT NULL,
    trip_date                timestamp,
    report_date              timestamp NOT NULL,
    engine_hours             text,
    in_motion_engine_hours   text,
    idling_engine_hours      text,
    avg_speed                numeric,
    max_speed                numeric,
    distance                 numeric,
    fuel_consumed            numeric,
    lph                      numeric,
    initial_fuel_level       numeric,
    final_fuel_level         numeric,
    total_fillings           integer,
    total_drains             integer,
    filled                   numeric,
    drained                  numeric,
    parkings                 text,
    PRIMARY KEY (report_date, vehicle_desc)
);

-- ── technoton_rest_equipment_utilization_daily ─────────────────────────────
-- The same table for everything that is not a MAN tipper: excavators, dozers,
-- the grader, the JCBs, the compactor, the hydra and the diesel tanker.
-- Written out in full rather than generated, because a migration is read far
-- more often than it is run.
CREATE TABLE IF NOT EXISTS technoton_rest_equipment_utilization_daily (
    id                       integer,
    vehicle_desc             text NOT NULL,
    trip_date                timestamp,
    report_date              timestamp NOT NULL,
    engine_hours             text,
    in_motion_engine_hours   text,
    idling_engine_hours      text,
    avg_speed                numeric,
    max_speed                numeric,
    distance                 numeric,
    fuel_consumed            numeric,
    lph                      numeric,
    initial_fuel_level       numeric,
    final_fuel_level         numeric,
    total_fillings           integer,
    total_drains             integer,
    filled                   numeric,
    drained                  numeric,
    parkings                 text,
    PRIMARY KEY (report_date, vehicle_desc)
);

-- No index beyond the primary key, and none is wanted. The key is
-- (report_date, vehicle_desc) ascending, which is the order every reader scans
-- it in: a date range, grouped by vehicle. The minute tables need their extra
-- trip_date DESC index because they are read latest-first within a day; these
-- have one row per day and nothing to order within it.

-- The application reads these as `mines_app` and never writes them -- the feed
-- owns them. Recorded so a rebuilt environment grants the same thing; skipped
-- where the role does not exist, as on a scratch database.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
        EXECUTE 'GRANT SELECT ON technoton_man_utilization_daily TO mines_app';
        EXECUTE 'GRANT SELECT ON technoton_rest_equipment_utilization_daily TO mines_app';
    END IF;
END
$$;
