-- 204 — a stage has a date, and a reason somebody can add to
--
-- Three things this fixes, all of them visible in the data as it stands.
--
-- THE DATE. The register has recorded 76 stage changes and every single one
-- of them started on the day it was typed, because the code wrote
-- CURRENT_DATE and the form never asked. A tipper that broke down on the
-- 22nd and was recorded on the 15th of the following month reads as having
-- worked for those three weeks. The column has always been there; nothing
-- ever filled it with the truth.
--
-- THE REASON. It is free text today, so "awaiting spares" is a sentence
-- rather than a fact you can count. The stage list itself cannot grow to
-- cover it: fourteen places across the routers, the services, a frontend
-- panel and two triggers hardcode
--      status NOT IN ('DISPOSED','SCRAPPED','CANNIBALISED')
-- and a ninth stage means auditing all fourteen, where the ones that are
-- missed fail silently by counting a parked machine as working. So the stage
-- list stays shut and a reason master opens underneath it. Adding "awaiting
-- customs clearance" next year is then a row somebody types, not a migration.
--
-- WHAT THE REGISTER COULD NOT SAY. 35 of 98 machines have no current stage
-- row at all, so for a third of the fleet there is no answer to how it got
-- where it is.

-- An ALTER TABLE takes ACCESS EXCLUSIVE, and a queued exclusive lock blocks
-- every reader behind it. Five seconds of waiting fails cleanly; the server
-- default of fifty takes the table down for everyone while it waits.
SET lock_timeout = '5s';

-- ── the reasons, which the mine owns ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS asset_stage_reason (
    stage_reason_id bigserial PRIMARY KEY,
    stage        text NOT NULL,
    code         text NOT NULL,
    label        text NOT NULL,
    -- What it means for the machine to be back. A reason that ends with the
    -- machine returning to work wants an expected date; one that ends the
    -- machine's life does not, and asking for it would be nonsense.
    expects_return boolean NOT NULL DEFAULT FALSE,
    -- Seeded rows may be switched off but not deleted: a lifecycle row from
    -- two years ago still points at one, and a dangling reason is worse than
    -- a retired one.
    is_system    boolean NOT NULL DEFAULT FALSE,
    is_active    boolean NOT NULL DEFAULT TRUE,
    sort_order   integer NOT NULL DEFAULT 100,
    created_by   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_by   text,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_stage_reason_stage CHECK (stage IN (
        'ACTIVE','MAINTENANCE','STANDBY','IDLE',
        'OFF_ROAD','CANNIBALISED','SCRAPPED','DISPOSED'))
);

CREATE UNIQUE INDEX IF NOT EXISTS asset_stage_reason_code_idx
    ON asset_stage_reason (stage, lower(btrim(code)));

COMMENT ON TABLE asset_stage_reason IS
    'Why a machine entered a stage, as a list the mine maintains itself. The '
    'stage says what the machine is; the reason says why, and is the half '
    'that differs between a routine service and a three-month wait for an '
    'imported part.';

-- ── what a stage change now carries ─────────────────────────────────────────
ALTER TABLE asset_lifecycle ADD COLUMN IF NOT EXISTS reason_code text;
ALTER TABLE asset_lifecycle ADD COLUMN IF NOT EXISTS expected_back_on date;
ALTER TABLE asset_lifecycle ADD COLUMN IF NOT EXISTS meter_reading numeric(12, 2);

COMMENT ON COLUMN asset_lifecycle.reason_code IS
    'asset_stage_reason.code for this stage. The free-text reason stays '
    'beside it: the code is what you count, the sentence is what you read.';
COMMENT ON COLUMN asset_lifecycle.expected_back_on IS
    'When the machine is expected back. The planner''s question, and the one '
    'that decides whether next month may count on it.';
COMMENT ON COLUMN asset_lifecycle.meter_reading IS
    'Hours or kilometres as the machine entered this stage. Without it the '
    'reading history has a hole exactly where the machine stopped, and '
    'hours-at-scrap cannot be worked out afterwards.';

-- An expected return date that falls before the stage began is a typo, and a
-- machine cannot be expected back before it left.
ALTER TABLE asset_lifecycle DROP CONSTRAINT IF EXISTS ck_lifecycle_expected_after_start;
ALTER TABLE asset_lifecycle ADD CONSTRAINT ck_lifecycle_expected_after_start
    CHECK (expected_back_on IS NULL OR expected_back_on >= started_on);

-- ── the reasons themselves ──────────────────────────────────────────────────
-- Seeded from how a chromite mine actually loses a machine. Every one of them
-- may be switched off if it does not match how Kaliapani speaks.
INSERT INTO asset_stage_reason (stage, code, label, expects_return, is_system, sort_order) VALUES
    ('ACTIVE',       'RETURNED_FROM_REPAIR', 'Back from repair',                  FALSE, TRUE, 10),
    ('ACTIVE',       'COMMISSIONED',         'Newly commissioned',                FALSE, TRUE, 20),
    ('ACTIVE',       'RETURNED_FROM_STANDBY','Taken off standby',                 FALSE, TRUE, 30),

    ('MAINTENANCE',  'ROUTINE_SERVICE',      'Routine service',                   TRUE,  TRUE, 10),
    ('MAINTENANCE',  'BREAKDOWN',            'Breakdown repair',                  TRUE,  TRUE, 20),
    ('MAINTENANCE',  'AWAITING_SPARES',      'Awaiting spares',                   TRUE,  TRUE, 30),
    ('MAINTENANCE',  'ACCIDENT_REPAIR',      'Accident repair',                   TRUE,  TRUE, 40),
    ('MAINTENANCE',  'WORKSHOP_QUEUE',       'Waiting for workshop capacity',     TRUE,  TRUE, 50),

    ('STANDBY',      'HELD_AS_SPARE',        'Held as a spare',                   TRUE,  TRUE, 10),
    ('STANDBY',      'NO_OPERATOR',          'No operator available',             TRUE,  TRUE, 20),

    ('IDLE',         'NO_WORK',              'No work allocated',                 TRUE,  TRUE, 10),
    ('IDLE',         'WEATHER',              'Weather',                           TRUE,  TRUE, 20),
    ('IDLE',         'FACE_NOT_READY',       'Face not ready',                    TRUE,  TRUE, 30),

    -- The four the fleet actually goes quiet on for months.
    ('OFF_ROAD',     'AWAITING_SPARES',      'Awaiting spares',                   TRUE,  TRUE, 10),
    ('OFF_ROAD',     'MAJOR_REPAIR_DECISION','Awaiting a decision on major repair',TRUE, TRUE, 20),
    ('OFF_ROAD',     'ACCIDENT_CLAIM',       'Accident — insurance claim open',   TRUE,  TRUE, 30),
    ('OFF_ROAD',     'STATUTORY_HOLD',       'Statutory hold (fitness, DGMS, pollution board)', TRUE, TRUE, 40),
    ('OFF_ROAD',     'OFF_HIRE_PENDING',     'Off-hire — awaiting return to owner', FALSE, TRUE, 50),
    ('OFF_ROAD',     'NO_WORK_LONG',         'No work for it this season',        TRUE,  TRUE, 60),

    ('CANNIBALISED', 'KEEP_OTHERS_RUNNING',  'Stripped to keep others running',   FALSE, TRUE, 10),
    ('CANNIBALISED', 'BEYOND_REPAIR',        'Beyond economic repair',            FALSE, TRUE, 20),

    ('SCRAPPED',     'BEYOND_REPAIR',        'Beyond economic repair',            FALSE, TRUE, 10),
    ('SCRAPPED',     'ACCIDENT_WRITE_OFF',   'Accident write-off',                FALSE, TRUE, 20),
    ('SCRAPPED',     'AGE',                  'Age — no longer serviceable',       FALSE, TRUE, 30),

    -- Sold and returned-to-owner are both "gone" and nothing alike: one
    -- fetches money, the other ends a hire. The hired fleet makes this the
    -- distinction the register most needs.
    ('DISPOSED',     'SOLD',                 'Sold',                              FALSE, TRUE, 10),
    ('DISPOSED',     'SCRAPPED_REMOVED',     'Scrapped and removed from site',    FALSE, TRUE, 20),
    ('DISPOSED',     'RETURNED_TO_OWNER',    'Returned to owner (off-hire)',      FALSE, TRUE, 30),
    ('DISPOSED',     'TRANSFERRED',          'Transferred to another unit',       FALSE, TRUE, 40)
ON CONFLICT (stage, lower(btrim(code))) DO NOTHING;

-- ── the third of the fleet that could not say how it got here ───────────────
-- The date is the best one on file and the row says which it is, because a
-- backfilled date that looks like a decision is worse than one that admits
-- what it is. Nothing is invented: a machine with neither date is left alone
-- rather than given today's.
INSERT INTO asset_lifecycle (asset_id, stage, started_on, reason, decided_by,
                             recorded_by)
SELECT a.asset_id,
       a.status,
       coalesce(a.commissioned_on, a.created_at::date),
       CASE WHEN a.commissioned_on IS NOT NULL
            THEN 'Opening position recorded by migration 204 — dated from when '
                 'the machine was commissioned, not from a decision on file'
            ELSE 'Opening position recorded by migration 204 — dated from when '
                 'the record was created, because nothing better is on file'
       END,
       NULL,
       'migration-204'
  FROM asset a
 WHERE NOT EXISTS (SELECT 1 FROM asset_lifecycle l
                    WHERE l.asset_id = a.asset_id AND l.ended_on IS NULL)
   AND coalesce(a.commissioned_on, a.created_at::date) IS NOT NULL;

-- ── who may edit the list ───────────────────────────────────────────────────
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order) VALUES
    ('platform.asset.stage_reason', 'Platform', 'Edit the stage reasons',
     'Add, rename and retire the reasons a machine can enter a stage for',
     FALSE, 545)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id)
SELECT r.role_id, p.permission_id FROM role r, permission p
WHERE p.code = 'platform.asset.stage_reason'
  AND r.code IN ('EQUIPMENT_REGISTRAR', 'EQUIPMENT_APPROVER', 'SUPERADMIN')
ON CONFLICT DO NOTHING;

-- ── prove it ────────────────────────────────────────────────────────────────
DO $guard$
DECLARE
    n_reasons  integer;
    n_stages   integer;
    n_orphan   integer;
    n_nostage  integer;
BEGIN
    SELECT count(*) INTO n_reasons FROM asset_stage_reason;
    IF n_reasons < 28 THEN
        RAISE EXCEPTION 'Only % reasons seeded; expected at least 28.', n_reasons;
    END IF;

    -- Every stage a machine can be in must offer at least one reason, or the
    -- form will ask a question it has no answers for.
    SELECT count(*) INTO n_stages FROM (
        SELECT unnest(ARRAY['ACTIVE','MAINTENANCE','STANDBY','IDLE',
                            'OFF_ROAD','CANNIBALISED','SCRAPPED','DISPOSED']) AS s
    ) x WHERE NOT EXISTS (
        SELECT 1 FROM asset_stage_reason r WHERE r.stage = x.s AND r.is_active);
    IF n_stages > 0 THEN
        RAISE EXCEPTION '% stage(s) have no active reason to offer.', n_stages;
    END IF;

    -- A reason that ends the machine's life must not ask when it is coming back.
    SELECT count(*) INTO n_orphan FROM asset_stage_reason
     WHERE expects_return AND stage IN ('CANNIBALISED','SCRAPPED','DISPOSED');
    IF n_orphan > 0 THEN
        RAISE EXCEPTION '% terminal reason(s) claim the machine returns.', n_orphan;
    END IF;

    -- The backfill is allowed to leave a machine out only if it genuinely has
    -- no date anywhere; it is never allowed to invent one.
    SELECT count(*) INTO n_nostage FROM asset a
     WHERE NOT EXISTS (SELECT 1 FROM asset_lifecycle l
                        WHERE l.asset_id = a.asset_id AND l.ended_on IS NULL)
       AND coalesce(a.commissioned_on, a.created_at::date) IS NOT NULL;
    IF n_nostage > 0 THEN
        RAISE EXCEPTION '% machine(s) could have been backfilled and were not.',
                        n_nostage;
    END IF;

    RAISE NOTICE 'Migration 204: % reasons, every stage covered, backfill complete.',
                 n_reasons;
END
$guard$;
