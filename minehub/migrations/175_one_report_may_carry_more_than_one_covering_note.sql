-- 175 — ONE REPORT MAY CARRY MORE THAN ONE COVERING NOTE
--
-- The mine circulates the Executive Summary to more than one audience, and
-- they do not want the same words. The HODs are asked to review their own
-- department; management is not asked anything.
--
-- A MAIL HAS ONE BODY. There is no way to give two readers different wording
-- inside one message, so different wording means different MESSAGES. That is
-- the whole reason this table exists: a CIRCULATION is one outgoing mail —
-- its own subject, its own covering note, its own To and its own Cc.
--
-- WHAT MUST NOT MULTIPLY IS THE RENDER. Producing the attachment costs about
-- thirty-five seconds of headless Chromium and comes out near 1.1 MB. The
-- runner renders ONCE per run and attaches the same bytes to every
-- circulation. Three audiences cost three SMTP conversations, not three
-- browsers.
--
-- THE WORDING MOVES OFF report_schedule. Migration 166 put `body_html` there,
-- one day before this one; `subject` has been there since 150. Keeping them
-- as a fallback beside the circulation's own copy would be two sources for
-- one sentence, and the screen would have to decide which it was showing.
-- They are copied into the schedule's first circulation and then dropped.
--
-- Numbering: 165 and 166 are the highest files in this branch, but the live
-- database already records 170, 171 and 172 from another workstream, with no
-- file here. 175 leaves 173 and 174 clear for whatever that team has in
-- flight. Stem order still replays: 150 creates the tables, 166 adds
-- body_html, 175 moves it out.

SET LOCAL search_path = minehub, public;

-- ALTER TABLE takes ACCESS EXCLUSIVE, and a queued exclusive lock blocks every
-- reader behind it. Five seconds of waiting costs nothing and fails cleanly.
SET lock_timeout = '5s';


-- -------------------------------------------------------------- circulations
CREATE TABLE IF NOT EXISTS report_circulation (
    circulation_id SERIAL      PRIMARY KEY,
    schedule_id    INTEGER     NOT NULL
                   REFERENCES report_schedule (schedule_id) ON DELETE CASCADE,

    -- What the people who maintain the list call this audience, e.g.
    -- "Department HODs" or "Management". Shown on the screen, never mailed.
    name           TEXT        NOT NULL,

    -- NULL means the built-in wording, exactly as it did on report_schedule.
    -- Not a frozen copy of today's default: a mine that never touched the
    -- words still receives later improvements to them.
    subject        TEXT,
    body_html      TEXT,

    sort_order     SMALLINT    NOT NULL DEFAULT 1,

    -- A circulation can be stood down without losing who was in it, which is
    -- what somebody does when an audience is paused for a month.
    enabled        BOOLEAN     NOT NULL DEFAULT TRUE,

    created_by     TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by     TEXT,
    updated_at     TIMESTAMPTZ,

    CONSTRAINT chk_report_circulation_name
        CHECK (btrim(name) <> ''),

    -- Same rule the schedule carried: blank is not "the default", it is a
    -- mail that goes out with an empty subject line.
    CONSTRAINT chk_report_circulation_subject
        CHECK (subject IS NULL OR btrim(subject) <> ''),
    CONSTRAINT chk_report_circulation_body
        CHECK (body_html IS NULL OR btrim(body_html) <> '')
);

-- Two audiences of one report may not share a name; the screen lists them by
-- name and two called "HODs" cannot be told apart by the person choosing.
CREATE UNIQUE INDEX IF NOT EXISTS uq_report_circulation_name
    ON report_circulation (schedule_id, lower(btrim(name)));

CREATE INDEX IF NOT EXISTS ix_report_circulation_schedule
    ON report_circulation (schedule_id, sort_order);

-- Lets a recipient's foreign key name BOTH columns, below, so a person cannot
-- be filed into a circulation that belongs to a different report.
-- Added only if absent, NOT dropped and re-added: the recipient foreign key
-- below depends on this constraint, so a DROP on a second run of this file
-- fails with "other objects depend on it". Found by running the rehearsal
-- twice, which is the only way that shows up.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname  = 'uq_report_circulation_id_schedule'
                      AND conrelid = 'report_circulation'::regclass) THEN
        ALTER TABLE report_circulation
            ADD CONSTRAINT uq_report_circulation_id_schedule
                UNIQUE (circulation_id, schedule_id);
    END IF;
END $$;

COMMENT ON TABLE  report_circulation IS
    'One outgoing mail: its own subject, covering note, To and Cc. A report may have several; the attachment is rendered once and shared by all of them.';
COMMENT ON COLUMN report_circulation.body_html IS
    'The covering note, as HTML. NULL = the built-in wording. Placeholders: {period} {period_long} {from} {to} {report} {generated_at}.';


-- Every schedule that exists keeps working: its current wording becomes its
-- first circulation. Written to survive a re-run after the columns are gone.
DO $$
BEGIN
    -- regclass, not information_schema with a hardcoded 'minehub'. The
    -- hardcoded form ignores search_path, so a rehearsal in a scratch schema
    -- asks the LIVE schema whether the column exists, takes the wrong branch
    -- and fails on a column the scratch table does not have. On a second
    -- environment it would misfire the same way.
    IF EXISTS (SELECT 1 FROM pg_attribute
                WHERE attrelid = 'report_schedule'::regclass
                  AND attname  = 'body_html'
                  AND NOT attisdropped) THEN
        INSERT INTO report_circulation
               (schedule_id, name, subject, body_html, sort_order, created_by)
        SELECT s.schedule_id, 'Main circulation', s.subject, s.body_html,
               1, 'migration-175'
          FROM report_schedule s
         WHERE NOT EXISTS (SELECT 1 FROM report_circulation c
                            WHERE c.schedule_id = s.schedule_id);
    ELSE
        INSERT INTO report_circulation
               (schedule_id, name, sort_order, created_by)
        SELECT s.schedule_id, 'Main circulation', 1, 'migration-175'
          FROM report_schedule s
         WHERE NOT EXISTS (SELECT 1 FROM report_circulation c
                            WHERE c.schedule_id = s.schedule_id);
    END IF;
END $$;


-- ------------------------------------------------- a recipient has an audience
ALTER TABLE report_recipient
    ADD COLUMN IF NOT EXISTS circulation_id INTEGER;

-- Everybody already on a list joins that report's first circulation, which is
-- the one carrying the wording they have been receiving.
UPDATE report_recipient r
   SET circulation_id = (SELECT min(c.circulation_id)
                           FROM report_circulation c
                          WHERE c.schedule_id = r.schedule_id)
 WHERE r.circulation_id IS NULL;

ALTER TABLE report_recipient
    ALTER COLUMN circulation_id SET NOT NULL;

-- BOTH columns, deliberately. A single-column reference would let somebody be
-- filed into another report's audience, and the mail would then go out under
-- a covering note written for a report they are not on the list for.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname  = 'fk_report_recipient_circulation'
                      AND conrelid = 'report_recipient'::regclass) THEN
        ALTER TABLE report_recipient
            ADD CONSTRAINT fk_report_recipient_circulation
                FOREIGN KEY (circulation_id, schedule_id)
                REFERENCES report_circulation (circulation_id, schedule_id)
                ON DELETE CASCADE;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_report_recipient_circulation
    ON report_recipient (circulation_id, active);

COMMENT ON COLUMN report_recipient.circulation_id IS
    'Which outgoing mail this person is on. The uniqueness rule stays schedule-wide: one live row per address per report, so nobody receives the same report twice under two different covering notes.';


-- ------------------------------------------------- the wording leaves here
-- Copied above. Two homes for one sentence is how a screen ends up showing
-- the version that is not the one being sent.
ALTER TABLE report_schedule DROP CONSTRAINT IF EXISTS chk_report_schedule_body;
ALTER TABLE report_schedule DROP CONSTRAINT IF EXISTS chk_report_schedule_subject;
ALTER TABLE report_schedule DROP COLUMN IF EXISTS body_html;
ALTER TABLE report_schedule DROP COLUMN IF EXISTS subject;
