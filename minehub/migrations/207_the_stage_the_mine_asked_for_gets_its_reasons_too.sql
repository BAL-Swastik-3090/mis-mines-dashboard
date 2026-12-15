-- 207 — the stage the mine asked for gets its reasons too
--
-- Migration 204 seeded 28 reasons across the eight stages that existed then.
-- 206 added De-hired and did not seed any, so the reason list on that one
-- stage would have opened empty.
--
-- It would still have saved -- the free-text "why" is what the form requires,
-- and the code is optional -- so nothing would have broken. It would just
-- have looked unfinished on the one stage the mine actually asked for, and
-- the first person to use it would reasonably conclude the feature was half
-- built.
--
-- Found while writing the user guide, which is the sort of thing writing a
-- user guide is for.

SET lock_timeout = '5s';

-- expects_return is FALSE on all of these. A de-hired machine goes back to
-- its owner; if it returns it is a new hire, which is a new stage change with
-- its own date, not the closing of this one.
INSERT INTO asset_stage_reason (stage, code, label, expects_return, is_system,
                                sort_order)
VALUES
  ('DE_HIRED', 'CONTRACT_ENDED',   'Contract ended',                  FALSE, TRUE, 10),
  ('DE_HIRED', 'NOT_REQUIRED',     'No longer required',              FALSE, TRUE, 20),
  ('DE_HIRED', 'RATE_NOT_AGREED',  'Rate not agreed on renewal',      FALSE, TRUE, 30),
  ('DE_HIRED', 'PERFORMANCE',      'Taken off hire on performance',   FALSE, TRUE, 40),
  ('DE_HIRED', 'OWNER_WITHDREW',   'Owner withdrew the machine',      FALSE, TRUE, 50)
ON CONFLICT DO NOTHING;

DO $guard$
DECLARE
    n     integer;
    bare  text;
BEGIN
    SELECT count(*) INTO n FROM asset_stage_reason
     WHERE stage = 'DE_HIRED' AND is_active;
    IF n < 5 THEN
        RAISE EXCEPTION 'De-hired has only % reason(s); expected five.', n;
    END IF;

    -- While we are here: no active stage should be left without a reason to
    -- offer. This is the check that would have caught 206's omission.
    SELECT string_agg(s.code, ', ') INTO bare
      FROM asset_stage s
     WHERE s.is_active
       AND NOT EXISTS (SELECT 1 FROM asset_stage_reason r
                        WHERE r.stage = s.code AND r.is_active);
    IF bare IS NOT NULL THEN
        RAISE EXCEPTION 'These stages have no reason to offer: %', bare;
    END IF;

    RAISE NOTICE 'Migration 207: De-hired has % reasons; every stage has one.', n;
END
$guard$;
