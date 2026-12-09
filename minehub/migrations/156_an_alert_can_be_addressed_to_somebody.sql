-- 156: an alert can be addressed to somebody.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- Every alert the bell has ever carried was about the estate: a weighbridge
-- that stopped weighing, a week's papers running out. Those are everybody's,
-- so platform_alert never needed to say who an alert was for, and
-- platform_alert_ack carried the only per-person fact there was — who had
-- read it.
--
-- Notes break that. "AMARENDRA asked for you on EX-1" is addressed to one
-- person. Raised the way every other alert is raised it would appear in
-- ninety people's bells, which is not a notification; it is a broadcast with
-- somebody's name in it, and the second one teaches everybody to ignore the
-- first.
--
-- ── NULL MEANS EVERYBODY, WHICH IS WHAT EVERY EXISTING ROW MEANS ────────────
-- A nullable array rather than a NOT NULL default of '{}': an empty array
-- would read as "addressed to nobody", and the migration would then have to
-- decide what every historical row meant. NULL says the question was never
-- asked of this row, which is exactly true of all of them.

SET lock_timeout = '5s';

ALTER TABLE platform_alert
    ADD COLUMN IF NOT EXISTS audience text[];

COMMENT ON COLUMN platform_alert.audience IS
    'Employee ids this alert is for. NULL means everybody who is permitted '
    'to see its family, which is what every alert before migration 156 was. '
    'Acknowledgement stays in platform_alert_ack -- being addressed and '
    'having read are different facts.';

-- The bell polls. Every poll asks "is this one mine", so the containment
-- test wants an index, and only open episodes are ever asked about.
CREATE INDEX IF NOT EXISTS platform_alert_audience
    ON platform_alert USING gin (audience)
    WHERE resolved_at IS NULL;

-- ── ownership, for the reason every view and table on this estate needs it ──
DO $$
DECLARE established_owner text;
BEGIN
    SELECT pg_get_userbyid(c.relowner) INTO established_owner
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'minehub' AND c.relname = 'asset';

    IF established_owner IS NOT NULL THEN
        EXECUTE format('ALTER TABLE minehub.platform_alert OWNER TO %I',
                       established_owner);
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON minehub.platform_alert TO mines_app';
    END IF;
END $$;
