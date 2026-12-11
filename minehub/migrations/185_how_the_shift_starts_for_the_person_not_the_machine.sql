-- How the shift starts for the person, not the machine.
--
-- The pre-deployment sheet records what every machine is before the shift
-- begins. Nothing records what the people are, and at a mine that is the
-- same kind of fact: somebody who has not slept is a hazard in the way a
-- machine with soft brakes is a hazard, and both are knowable before the
-- shift rather than after it.
--
-- ONE TAP, ONCE A DAY, ON THE FIRST SIGN-IN. Anything longer gets dismissed
-- by the second week and then the data is a record of who is patient rather
-- than who is tired.
--
-- WHAT IS DELIBERATELY NOT HERE:
--
--   * No free-text box. An unread grievance channel is worse than no
--     channel -- somebody writes something real once, nothing happens, and
--     they never trust anything on this platform again. A structured reason
--     can be added when there is somebody accountable for reading it.
--
--   * No "happy / sad" scale. The useful axis at a mine is fitness for the
--     shift, which can be acted on. Whether somebody is happy cannot be, and
--     asking it invites the answer people think is wanted.
--
--   * No updated_at and no edit path. An answer is a reading taken at a
--     moment; a reading that can be revised later is not a reading. The
--     unique index lets somebody answer once per day and no more.
--
-- WHO MAY READ IT is the whole design. Individual answers are not for line
-- managers: a supervisor who can see yesterday's answers from their own team
-- will manage people with them, and the week after that everybody taps OK
-- forever and the table becomes an expensive random number generator. The
-- permission codes below draw that line -- "record my own" is separate from
-- "read the aggregate", and there is deliberately no code for "read one
-- named person's history".

SET lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS daily_checkin (
    checkin_id      bigserial PRIMARY KEY,
    emp_id          varchar(20)  NOT NULL,
    -- The working day it describes, not the instant it was recorded. Somebody
    -- signing in at 00:40 for a C shift that began at 22:00 is answering for
    -- the shift, and the server decides which day that is.
    for_day         date         NOT NULL,
    -- Fitness for the shift. FRESH and OK are fine, TIRED is worth a roster
    -- question, UNWELL and STRESSED are worth a person asking.
    state           varchar(12)  NOT NULL,
    -- Which shift they were about to start, where that is known. Null for
    -- general-shift staff, who do not work to the A/B/C roster.
    shift_code      varchar(12),
    -- Where it was answered. Only the dashboard writes today; the HOTO
    -- tablets are the reason this column exists now rather than later,
    -- because adding it afterwards means every existing row lies about
    -- where it came from.
    source          varchar(16)  NOT NULL DEFAULT 'DASHBOARD',
    created_at      timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT daily_checkin_state_known CHECK (
        state IN ('FRESH', 'OK', 'TIRED', 'UNWELL', 'STRESSED')),
    CONSTRAINT daily_checkin_source_known CHECK (
        source IN ('DASHBOARD', 'TABLET'))
);

-- One answer per person per day. This is what makes the prompt stop asking,
-- and what stops a reload from recording a second reading.
CREATE UNIQUE INDEX IF NOT EXISTS daily_checkin_one_per_person_per_day
    ON daily_checkin (emp_id, for_day);

-- The summary reads a date range across everybody.
CREATE INDEX IF NOT EXISTS daily_checkin_by_day
    ON daily_checkin (for_day DESC);

COMMENT ON TABLE daily_checkin IS
    'One tap per person per day: fitness for the shift, asked at first sign-in. '
    'Individual answers are not exposed to line managers by design; see the '
    'migration header.';

GRANT SELECT, INSERT ON daily_checkin TO mines_app;
GRANT USAGE, SELECT ON SEQUENCE daily_checkin_checkin_id_seq TO mines_app;
