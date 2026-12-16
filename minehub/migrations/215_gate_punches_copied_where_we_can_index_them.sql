-- 215 · Gate punches, copied where we can index them
--
-- WHY. The Manpower > Activity tab read the face readers' SQL Server live, on
-- every load, and took 10 to 25 seconds -- longer when the HR application was
-- busy, long enough that the page gave up. Measured 16 Dec 2026: counting a
-- fortnight of punches for the mine's 236 people takes 0.2 s, because the
-- readers' one index (EmployeeID, DeviceID, PunchTime, InOutMode) answers it on
-- its own. Reading the same 5,149 rows takes 17 s, because AttendanceDate --
-- the day a punch counts against -- is not in that index, so the server fetches
-- every row from disk separately, about 3 ms each.
--
-- So the punches are copied here once, as they arrive, and the screen reads
-- this copy. app/services/punch_sync.py keeps it current: every two minutes it
-- compares keys (the fast, index-only read) and fetches only the rows that are
-- new; once a night it re-checks the last forty days the same way, so a punch
-- corrected or removed at the reader is corrected or removed here too.
--
-- The readers' database is NOT changed by any of this. It is read, never
-- written.
--
-- No BEGIN/COMMIT: rehearse it in a transaction and roll back.

SET lock_timeout = '5s';
SET search_path = minehub, public;

-- ── the punches ─────────────────────────────────────────────────────────────
-- Keyed on the readers' own unique index, so a punch is never copied twice
-- and a key comparison is exact. emp_id is the readers' internal integer;
-- emp_no is the employee number the rest of the platform matches on.
CREATE TABLE IF NOT EXISTS frs_punch (
    emp_id          bigint       NOT NULL,
    device_id       integer      NOT NULL,
    punch_time      timestamp    NOT NULL,   -- reader-local time, as the reader holds it
    in_out          smallint     NOT NULL,   -- 1 in, 2 out, as InOutMode
    emp_no          text         NOT NULL,
    attendance_date date         NOT NULL,   -- the day the reader counts it against
    copied_at       timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT frs_punch_pkey PRIMARY KEY (emp_id, device_id, punch_time, in_out)
);

-- The register: a range of days for a list of people.
CREATE INDEX IF NOT EXISTS frs_punch_emp_day_idx
    ON frs_punch (emp_no, attendance_date);
-- The sync's own window comparisons, which are by punch time.
CREATE INDEX IF NOT EXISTS frs_punch_time_idx
    ON frs_punch (punch_time);

-- ── the readers' names for their gates ──────────────────────────────────────
CREATE TABLE IF NOT EXISTS frs_device (
    device_id   integer PRIMARY KEY,
    name        text    NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- ── who has been copied, and from when ──────────────────────────────────────
-- A person is read from this copy only once their history from covered_from
-- has been copied. Somebody added to the register tomorrow is read live until
-- the next pass has copied them, and from this table after that.
CREATE TABLE IF NOT EXISTS frs_punch_coverage (
    emp_id        bigint PRIMARY KEY,
    emp_no        text   NOT NULL,
    covered_from  date   NOT NULL,
    covered_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS frs_punch_coverage_emp_no_idx
    ON frs_punch_coverage (emp_no);

-- ── how the copy is doing ───────────────────────────────────────────────────
-- One row. The screen says "punches as of" from last_ok_at, so a copy that has
-- stopped is visible rather than silently old.
CREATE TABLE IF NOT EXISTS frs_punch_sync (
    sync_id        smallint PRIMARY KEY DEFAULT 1 CHECK (sync_id = 1),
    last_run_at    timestamptz,
    last_ok_at     timestamptz,
    last_deep_at   timestamptz,               -- the nightly forty-day re-check
    last_added     integer NOT NULL DEFAULT 0,
    last_removed   integer NOT NULL DEFAULT 0,
    last_seconds   numeric(8, 2),
    last_error     text,
    -- Employee numbers on the register that the readers do not know at all.
    -- Without this, "not copied yet" and "never punches here" look the same,
    -- and either the screen falls back to the slow live read for ever or it
    -- reads a person as absent who was simply never copied.
    unmatched      text[] NOT NULL DEFAULT '{}'
);
INSERT INTO frs_punch_sync (sync_id) VALUES (1) ON CONFLICT DO NOTHING;

GRANT SELECT, INSERT, UPDATE, DELETE ON frs_punch          TO mines_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON frs_device         TO mines_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON frs_punch_coverage TO mines_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON frs_punch_sync     TO mines_app;
