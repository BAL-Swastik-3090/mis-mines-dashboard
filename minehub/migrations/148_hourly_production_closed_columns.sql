-- 148 · Hourly production: a column closed for the day
-- RENUMBERED 142 -> 148 on 2026-12-05: the developer's branch took 140, 142 and 143
-- for other changes. This file was applied to the shared database under its old
-- number, so rows it wrote there carry 'migration-142'. It is idempotent: running
-- it again changes nothing.
-- ===========================================================================
--
-- On most days only some of the sheet's working points are worked. In the
-- workbook the supervisor hid the rest; on the form each column has an ×
-- that closes it for that day, and the column folds to a thin strip.
--
--   mines_hourly_point_day   one row per (day, point) the supervisor set:
--                            is_closed TRUE = not worked that day, FALSE =
--                            opened again.
--
-- A day with no rows of its own takes the closed set of the latest earlier
-- day that has rows -- the way the workbook's next sheet started as a copy
-- of the last one. The first × on a day copies that set onto the day, so
-- each day stands on its own afterwards.
--
-- A column with trips on a day is never shown closed that day, whatever the
-- row says: closing must not hide figures. The service refuses to close one.
--
-- Every change is logged in mines_hourly_log as field POINT on that
-- report_date, 'open' -> 'closed' or back (the existing CHECKs allow it).
--
-- No COMMIT of its own: rehearsable inside a transaction.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

CREATE TABLE IF NOT EXISTS mines_hourly_point_day (
    report_date  date         NOT NULL,
    point_id     bigint       NOT NULL REFERENCES mines_hourly_point (point_id),
    is_closed    boolean      NOT NULL,
    entry_id     varchar(50)  NOT NULL,
    entry_date   timestamptz  NOT NULL DEFAULT now(),
    updated_at   timestamptz  NOT NULL DEFAULT now(),
    updated_by   varchar(50),
    PRIMARY KEY (report_date, point_id)
);
