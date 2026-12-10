-- 160: how long a machine is expected to be down.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- The mine's own pre-deployment sheet has written "Running B/D" or "Long B/D"
-- against every stopped machine, every shift, for as long as the sheet has
-- existed. The estate cannot express that difference at all.
--
-- It is not a nicety. Of the eleven machines down on the 8 December sheet, ten
-- are Running B/D and one — Dozer BD 65, transmission failure — is Long B/D.
-- The ten are coming back; the one is not, and planning a shift around it is
-- planning around a machine that will not arrive. A board that shows eleven
-- identical red rows hides the only one that changes what you do next.
--
-- ── WHY A COLUMN AND NOT A NEW STATE ────────────────────────────────────────
-- BREAKDOWN_LONG as a sixth state would mean every query that asks "is this
-- machine stopped" has to learn a second word for stopped, and the ones that
-- are not updated would quietly treat a long breakdown as working. The kind of
-- breakdown is a property OF the breakdown, so it goes next to it.

SET lock_timeout = '5s';

ALTER TABLE availability_event
    ADD COLUMN IF NOT EXISTS down_kind text;

--: RUNNING: expected back, usually this shift or the next -- the mine writes
--: "Running B/D". LONG: out of service for a while, "Long B/D". Null for
--: every state that is not a breakdown, and for the 31 rows written before
--: this column existed, which nobody can retroactively classify honestly.
ALTER TABLE availability_event
    DROP CONSTRAINT IF EXISTS availability_event_down_kind;
ALTER TABLE availability_event
    ADD CONSTRAINT availability_event_down_kind
    CHECK (down_kind IS NULL OR down_kind IN ('RUNNING', 'LONG'));

COMMENT ON COLUMN availability_event.down_kind IS
    'For a breakdown: RUNNING (expected back shortly) or LONG (out for a '
    'while). The mine''s pre-deployment sheet calls these Running B/D and '
    'Long B/D. Null on anything that is not a breakdown.';

--: The shift a declaration was made FOR, which is not the same as when it was
--: typed: the pre-deployment sheet for A shift is filled in before A shift
--: starts, and a sheet filled in late is still that shift's sheet. Without
--: this, "what did we declare for A shift" can only be guessed from a
--: timestamp, and the guess is wrong exactly when somebody was running late.
ALTER TABLE availability_event
    ADD COLUMN IF NOT EXISTS declared_for date;

CREATE INDEX IF NOT EXISTS availability_event_declared
    ON availability_event (declared_for, asset_id)
 WHERE declared_for IS NOT NULL;

COMMENT ON COLUMN availability_event.declared_for IS
    'The production day this was declared for, when it came from the '
    'pre-deployment sheet. Null for events raised by HOTO or telematics.';

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
        GRANT SELECT, INSERT, UPDATE ON availability_event TO mines_app;
        GRANT USAGE, SELECT ON SEQUENCE availability_event_availability_event_id_seq
            TO mines_app;
    END IF;
END $$;
