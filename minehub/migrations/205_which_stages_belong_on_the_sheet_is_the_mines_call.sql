-- 205 — which stages belong on the pre-deployment sheet is the mine's call
--
-- The sheet has always listed exactly two of the eight stages, because
-- predeployment.IN_SERVICE is a tuple in the source:
--
--     IN_SERVICE = ("ACTIVE", "MAINTENANCE")
--
-- Which was right, and is quietly a trap. Standby and Idle hold no machines
-- today, so nobody has met it — but Standby means "serviceable, not deployed"
-- and Idle means "available, nothing to do", and both describe a machine that
-- is fit and standing on site. The moment a supervisor parks a tipper as
-- Standby, meaning exactly what the word is for, tomorrow's sheet has one
-- machine fewer. No error, no warning. The count just drops.
--
-- Migration 204 made the stage list worth using, which makes that trap much
-- likelier to spring. So the rule moves out of the source and into a setting
-- the mine can see and change, and the screen grows the switch for it.
--
-- The default is what the code has always done, so nothing moves on apply.

SET lock_timeout = '5s';

INSERT INTO platform_setting (key, value, description, updated_by, updated_at)
VALUES ('predeployment.in_service_stages',
        'ACTIVE,MAINTENANCE',
        'Which register stages appear on the pre-deployment sheet. A machine '
        'in any other stage is not listed and cannot be declared against, '
        'because the sheet would be asking the mine to declare a status for a '
        'machine it has sold.',
        'migration-205', now())
ON CONFLICT (key) DO NOTHING;

-- ── prove it ────────────────────────────────────────────────────────────────
DO $guard$
DECLARE
    v text;
    bad text;
BEGIN
    SELECT value INTO v FROM platform_setting
     WHERE key = 'predeployment.in_service_stages';
    IF v IS NULL THEN
        RAISE EXCEPTION 'The setting was not written.';
    END IF;

    -- Every stage named has to be one a machine can actually be in, or the
    -- sheet would filter on a word the register cannot hold and come back
    -- empty with nothing to explain it.
    SELECT string_agg(s, ', ') INTO bad
      FROM unnest(string_to_array(v, ',')) AS s
     WHERE btrim(s) <> ALL (ARRAY['ACTIVE','MAINTENANCE','STANDBY','IDLE',
                                  'OFF_ROAD','CANNIBALISED','SCRAPPED','DISPOSED']);
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION 'The setting names stages that do not exist: %', bad;
    END IF;

    RAISE NOTICE 'Migration 205: pre-deployment sheet set to %', v;
END
$guard$;
