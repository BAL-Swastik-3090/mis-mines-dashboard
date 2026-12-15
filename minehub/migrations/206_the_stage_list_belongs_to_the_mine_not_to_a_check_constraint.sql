-- 206 — the stage list belongs to the mine, not to a CHECK constraint
--
-- Migration 204 opened the reasons and deliberately left the stages shut,
-- because fourteen places hardcode which stages mean "not working" and a
-- ninth stage would mean auditing all fourteen, where the ones missed fail
-- silently by counting a parked machine as working.
--
-- That was the right call for a reason list. It is the wrong call for the
-- mine: there is no stage for a hired machine sent back to its owner. It is
-- recorded as DISPOSED, which also means sold for scrap, so the register
-- cannot tell a machine that earned money from one that merely left.
--
-- So the stages open too — and the fourteen places stop being hardcoded
-- rather than growing to fifteen. Every one of them is asking one of a small
-- number of questions, and each becomes a column the mine sets:
--
--   in_fleet        counts in productivity, fuel, manpower, the shift report
--   in_service      the Equipment 360 "In service" filter
--   on_sheet        the pre-deployment sheet asks about it each morning
--   can_deploy      readiness lets it go to work
--   expects_return  the form offers a date it is expected back
--   needs_dispose_right  only platform.asset.dispose may set it
--
-- TWO SCREENS HAVE BEEN DISAGREEING. EquipmentPanel.tsx counted Standby and
-- Idle as "in service"; the pre-deployment sheet did not. Same words, two
-- answers, and nothing to tell anybody. They are now two columns, set
-- deliberately rather than by accident of where the list was written.
--
-- The seed reproduces exactly what the code does today, so the day this
-- ships nothing moves.

SET lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS asset_stage (
    stage_id    bigserial PRIMARY KEY,
    code        text NOT NULL UNIQUE,
    label       text NOT NULL,
    sort_order  integer NOT NULL DEFAULT 100,
    is_active   boolean NOT NULL DEFAULT TRUE,

    in_fleet            boolean NOT NULL DEFAULT TRUE,
    in_service          boolean NOT NULL DEFAULT TRUE,
    on_sheet            boolean NOT NULL DEFAULT FALSE,
    can_deploy          boolean NOT NULL DEFAULT TRUE,
    expects_return      boolean NOT NULL DEFAULT FALSE,
    needs_dispose_right boolean NOT NULL DEFAULT FALSE,

    -- Seeded stages may be renamed and remapped but not deleted: asset rows
    -- and years of asset_lifecycle history point at these codes.
    is_system   boolean NOT NULL DEFAULT FALSE,
    created_by  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_by  text,
    updated_at  timestamptz NOT NULL DEFAULT now(),

    -- A machine that cannot be sent to work cannot be on the sheet that asks
    -- what it is doing today, and a stage nothing counts cannot be a stage
    -- the register calls "in service". Caught here rather than left to each
    -- screen to handle a combination nobody meant.
    CONSTRAINT ck_stage_sheet_needs_deploy
        CHECK (NOT on_sheet OR can_deploy),
    CONSTRAINT ck_stage_service_needs_fleet
        CHECK (NOT in_service OR in_fleet)
);

COMMENT ON TABLE asset_stage IS
    'Where a machine can be in its life, as a list the mine maintains. The '
    'booleans are what the code used to hardcode: each one is a question some '
    'screen asks about a machine, answered once here instead of in fourteen '
    'places.';

-- ── today's behaviour, written down ────────────────────────────────────────
-- can_deploy is TRUE for off road on purpose: readiness warns rather than
-- refuses, because "not expected back this month" is a planning fact and a
-- machine patched up for a day happens. The warning now falls out of the
-- columns -- in the fleet, but not in service -- rather than being a third
-- state nobody can set.
INSERT INTO asset_stage (code, label, sort_order, in_fleet, in_service,
                         on_sheet, can_deploy, expects_return,
                         needs_dispose_right, is_system) VALUES
  ('ACTIVE',       'Working',      10, TRUE,  TRUE,  TRUE,  TRUE,  FALSE, FALSE, TRUE),
  ('MAINTENANCE',  'In workshop',  20, TRUE,  TRUE,  TRUE,  TRUE,  TRUE,  FALSE, TRUE),
  ('STANDBY',      'Standby',      30, TRUE,  TRUE,  FALSE, TRUE,  TRUE,  FALSE, TRUE),
  ('IDLE',         'Idle',         40, TRUE,  TRUE,  FALSE, TRUE,  TRUE,  FALSE, TRUE),
  ('OFF_ROAD',     'Off road',     50, TRUE,  FALSE, FALSE, TRUE,  TRUE,  FALSE, TRUE),
  ('CANNIBALISED', 'Cannibalised', 60, FALSE, FALSE, FALSE, FALSE, FALSE, FALSE, TRUE),
  ('SCRAPPED',     'Scrapped',     70, FALSE, FALSE, FALSE, FALSE, FALSE, TRUE,  TRUE),
  ('DISPOSED',     'Disposed',     80, FALSE, FALSE, FALSE, FALSE, FALSE, TRUE,  TRUE)
ON CONFLICT (code) DO NOTHING;

-- The one the mine actually asked for. A hired machine sent back has left the
-- fleet without being sold, which DISPOSED could not say.
INSERT INTO asset_stage (code, label, sort_order, in_fleet, in_service,
                         on_sheet, can_deploy, expects_return,
                         needs_dispose_right, is_system) VALUES
  ('DE_HIRED', 'De-hired', 75, FALSE, FALSE, FALSE, FALSE, FALSE, TRUE, FALSE)
ON CONFLICT (code) DO NOTHING;

-- ── whatever the sheet is set to now wins over the seed ────────────────────
-- Migration 205 put this in platform_setting. One place to map things is the
-- point of this migration, so the value moves onto the stage and the setting
-- goes, rather than leaving two answers to the same question.
DO $move$
DECLARE
    v text;
BEGIN
    SELECT value INTO v FROM platform_setting
     WHERE key = 'predeployment.in_service_stages';
    IF v IS NOT NULL AND btrim(v) <> '' THEN
        UPDATE asset_stage SET on_sheet = FALSE;
        UPDATE asset_stage SET on_sheet = TRUE
         WHERE code = ANY (SELECT btrim(x) FROM unnest(string_to_array(v, ',')) x);
        -- A stage that cannot be deployed must not be left on the sheet by
        -- the move; the constraint would refuse it anyway, and this says why.
        UPDATE asset_stage SET on_sheet = FALSE WHERE NOT can_deploy;
        DELETE FROM platform_setting
         WHERE key = 'predeployment.in_service_stages';
    END IF;
END
$move$;

-- ── the constraint becomes a list ──────────────────────────────────────────
-- asset.status was guarded by a CHECK naming eight words. A ninth could not be
-- added without a migration, which is exactly what this is undoing.
ALTER TABLE asset DROP CONSTRAINT IF EXISTS asset_status_check;
ALTER TABLE asset DROP CONSTRAINT IF EXISTS asset_status_fk;
ALTER TABLE asset ADD CONSTRAINT asset_status_fk
    FOREIGN KEY (status) REFERENCES asset_stage (code)
    ON UPDATE CASCADE;

-- The reason list points at stages too, and had its own copy of the eight.
ALTER TABLE asset_stage_reason DROP CONSTRAINT IF EXISTS ck_stage_reason_stage;
ALTER TABLE asset_stage_reason DROP CONSTRAINT IF EXISTS asset_stage_reason_stage_fk;
ALTER TABLE asset_stage_reason ADD CONSTRAINT asset_stage_reason_stage_fk
    FOREIGN KEY (stage) REFERENCES asset_stage (code) ON UPDATE CASCADE;

-- ── the fuel trigger stops carrying its own copy ───────────────────────────
-- Migration 076 decides whether a new machine is an active fuel consumer with
-- a literal NOT IN ('DISPOSED','SCRAPPED','CANNIBALISED'). Left alone, a
-- machine registered as De-hired would be created as an active consumer.
-- Taken from the live definition and changed in exactly one line, rather
-- than retyped: the function fills ten columns and picks a meter kind from a
-- list of vehicle types, and a rewrite from memory would have quietly lost
-- some of that. The name is fuel_consumer_for_asset, not _from_.
CREATE OR REPLACE FUNCTION fuel_consumer_for_asset() RETURNS trigger
LANGUAGE plpgsql AS $fuel$
DECLARE
    tname text;
BEGIN
    SELECT UPPER(name) INTO tname FROM asset_type
     WHERE asset_type_id = NEW.asset_type_id;

    INSERT INTO fuel_consumer (code, label, kind, asset_id, meter_kind,
                               tank_capacity_l, is_active, created_by)
    SELECT NEW.fleet_code,
           COALESCE(NULLIF(TRIM(NEW.nickname), ''), NEW.fleet_code),
           'ASSET', NEW.asset_id,
           CASE WHEN tname IN ('CAR', 'SUV', 'MUV', 'BUS', 'PICKUP',
                               'MOTORCYCLE', 'AMBULANCE', 'MAINTENANCE VAN',
                               'TRAILER') THEN 'KM'
                WHEN UPPER(COALESCE(NEW.reading_uom, '')) IN ('KM') THEN 'KM'
                WHEN UPPER(COALESCE(NEW.reading_uom, '')) IN ('HOURS','HR','HMR')
                     THEN 'HMR'
                ELSE 'NONE' END,
           NEW.tank_capacity_l,
           -- This was a literal NOT IN naming the three write-off stages.
           -- Now the mine's own answer, so a machine registered as De-hired
           -- is not created as an active fuel consumer. The old list is NOT
           -- quoted here on purpose: a grep for a stage name should find the
           -- places that still decide something, not a comment about one.
           COALESCE((SELECT s.in_fleet FROM asset_stage s
                      WHERE s.code = NEW.status), TRUE),
           'trigger: new asset'
     WHERE NOT EXISTS (SELECT 1 FROM fuel_consumer WHERE asset_id = NEW.asset_id)
       AND NOT EXISTS (SELECT 1 FROM fuel_consumer WHERE code = NEW.fleet_code);
    RETURN NEW;
END $fuel$;

-- ── who may edit the list ──────────────────────────────────────────────────
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order) VALUES
    ('platform.asset.stage', 'Platform', 'Edit the stage list',
     'Add, rename and remap the stages a machine can be in, and what each one '
     'means for the fleet, the sheet and deployment', TRUE, 535)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id)
SELECT r.role_id, p.permission_id FROM role r, permission p
WHERE p.code = 'platform.asset.stage'
  AND r.code IN ('EQUIPMENT_APPROVER', 'SUPERADMIN')
ON CONFLICT DO NOTHING;

-- ── prove it ───────────────────────────────────────────────────────────────
DO $guard$
DECLARE
    n        integer;
    orphans  integer;
    sheet    text;
BEGIN
    SELECT count(*) INTO n FROM asset_stage;
    IF n < 9 THEN
        RAISE EXCEPTION 'Only % stages seeded; expected the eight plus De-hired.', n;
    END IF;

    -- The foreign key would have refused this, but saying it out loud is how
    -- the next person knows it was checked rather than hoped for.
    SELECT count(*) INTO orphans FROM asset a
     WHERE NOT EXISTS (SELECT 1 FROM asset_stage s WHERE s.code = a.status);
    IF orphans > 0 THEN
        RAISE EXCEPTION '% machine(s) are in a stage the list does not hold.', orphans;
    END IF;

    -- Nothing may move on apply: the sheet must still carry exactly what
    -- migration 205's setting said, which was the code's own behaviour.
    SELECT string_agg(code, ',' ORDER BY sort_order) INTO sheet
      FROM asset_stage WHERE on_sheet;
    IF sheet IS DISTINCT FROM 'ACTIVE,MAINTENANCE' THEN
        RAISE EXCEPTION 'The sheet would change on apply: now %', sheet;
    END IF;

    IF EXISTS (SELECT 1 FROM asset_stage WHERE on_sheet AND NOT can_deploy) THEN
        RAISE EXCEPTION 'A stage is on the sheet that cannot be deployed.';
    END IF;

    RAISE NOTICE 'Migration 206: % stages, sheet carries %', n, sheet;
END
$guard$;
