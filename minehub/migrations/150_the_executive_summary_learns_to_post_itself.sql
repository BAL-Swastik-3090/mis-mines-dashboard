-- ===========================================================================
-- 150 · The Executive Summary learns to post itself
-- ===========================================================================
--
-- The Export to HTML button on the Executive Summary writes a self-contained
-- file: the page's styles resolved against the window it was captured in, the
-- Plant Output trend chart's rows and builder functions inlined beside a copy
-- of ECharts, and every other section photographed. It is the report the mine
-- actually circulates. Until now somebody had to be at a screen at 14:00 to
-- press it.
--
-- These three tables are what lets the platform press it instead: WHEN to
-- render, WHO receives it, and WHAT HAPPENED each time it ran.
--
-- ── WHY report_run IS NOT OPTIONAL ──────────────────────────────────────────
-- The realistic production failure here is not a crash. It is an email that
-- silently does not arrive — SMTP refuses once, the render times out, the
-- container restarts at 13:59 — and nobody notices, because the absence of a
-- mail looks exactly like a mail you have not read yet. A report nobody can
-- prove was sent is worse than no report, since the figures are assumed to
-- have been circulated.
--
-- So every attempt writes a row before it does anything, and closes that row
-- with what became of it. The unique index below is the other half of that:
-- it is an IDEMPOTENCY KEY, not bookkeeping. A scheduled run is identified by
-- (schedule, business day), so a worker that wakes twice — and there are two
-- gunicorn workers, see backend/Dockerfile — cannot send the mine's figures
-- out twice. Only 'running' and 'sent' hold the key; a failed attempt
-- releases it so a retry is allowed.
--
-- ── WHY THE REPORT KEY IS CHECKED TO ONE VALUE ──────────────────────────────
-- A scheduler that renders a URL handed to it is an SSRF engine: anyone who
-- can write a row chooses what the server fetches, from inside the network.
-- The renderer therefore maps a KEY to a page, and the key is checked here as
-- well, so a row that names a report nothing can render cannot be filed at
-- all. Adding the MIS, OEE or LCM exports later means relaxing this CHECK in
-- the same migration that teaches the renderer the new key — deliberately
-- paired, so neither half can arrive alone.
--
-- ── WHY THE OPENING VIEW IS STATED, NOT INHERITED ─────────────────────────
-- PlantOutputTrendChart exports `initial: { loc, picked, param }` — and the
-- comment on it reads "the state the exporter was looking at — not the
-- component's defaults. Somebody who filters to F3 and exports means to send
-- F3." At 14:00 nobody is looking at anything, so there is no such state to
-- capture and the headless browser would land on whatever the component
-- happens to default to. That is a view chosen by accident.
--
-- So the mine states it instead of inheriting it. The column DEFAULT below is
-- EVERY LOCATION AND EVERY FURNACE, on Cr% -- the view that assumes nothing
-- about which furnace the reader cares about, and the one the mine asked for.
--
-- `"picked": []` is not "no furnaces". The chart reads an empty set as every
-- furnace the location has (PlantOutputTrendChart.tsx:101-104); that is the
-- component's own idiom for "all", not an empty column.
--
-- It is only an OPENING view. The chart in the file stays live, so the reader
-- narrows to F3 themselves after opening it -- which is the whole reason the
-- export carries the builder functions rather than a picture. The file holds
-- every row either way, so a narrower opening view would hide rows, not save
-- bytes.

-- Unqualified table names below. SET LOCAL is what decides where they
-- land -- there is no `minehub.` prefix to rewrite. See CLAUDE.md on the
-- checker that passes judgement on an empty scratch schema.
SET LOCAL search_path = minehub, public;
SET lock_timeout = '5s';


-- ------------------------------------------------------------------ schedule
CREATE TABLE IF NOT EXISTS report_schedule (
    schedule_id   SERIAL       PRIMARY KEY,

    -- Which report. Checked, and mapped to a page by the renderer. See above.
    report_key    TEXT         NOT NULL,

    -- Local wall-clock time, read in the container's TZ (Asia/Kolkata, set in
    -- docker-compose.yml for both services). A time, not a timestamp: 14:00
    -- means 14:00 every day it runs, which is not a fixed offset once a
    -- timezone has a transition.
    send_at       TIME         NOT NULL,

    -- ISO day numbers: 1 = Monday ... 7 = Sunday.
    days          SMALLINT[]   NOT NULL DEFAULT ARRAY[1,2,3,4,5,6,7]::SMALLINT[],

    -- Which window the rendered report covers. The screen follows whatever
    -- filter a person left on it; an unattended run needs a stated rule.
    date_window   TEXT         NOT NULL DEFAULT 'mtd_to_last_completed',

    -- The opening view for the file's live chart. All locations, all furnaces,
    -- Cr%. Stated, not inherited -- see the note above.
    view_state    JSONB        NOT NULL
                  DEFAULT '{"plant_output":{"loc":"ALL","picked":[],"param":"cr"}}'::JSONB,

    subject       TEXT,

    -- Ships OFF. A schedule that mailed the company the moment this migration
    -- landed would be a surprise, and the first send should be a test to one
    -- address that somebody is watching for.
    enabled       BOOLEAN      NOT NULL DEFAULT FALSE,

    created_by    TEXT,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),

    CONSTRAINT chk_report_schedule_key
        CHECK (report_key IN ('executive_summary')),

    CONSTRAINT chk_report_schedule_window
        CHECK (date_window IN ('mtd_to_last_completed', 'previous_day')),

    -- An empty array would be a schedule that is enabled and never runs, which
    -- reads as broken rather than as off.
    CONSTRAINT chk_report_schedule_days
        CHECK (days <@ ARRAY[1,2,3,4,5,6,7]::SMALLINT[]
               AND COALESCE(array_length(days, 1), 0) >= 1)
);

-- One live schedule per report. A second row for the same report is two mails
-- a day that nobody asked for, and the likeliest way to get one is a duplicate
-- save rather than a decision.
CREATE UNIQUE INDEX IF NOT EXISTS uq_report_schedule_key
    ON report_schedule (report_key);

COMMENT ON TABLE  report_schedule IS
    'When each exported report is rendered and posted. One row per report.';
COMMENT ON COLUMN report_schedule.view_state IS
    'Opening view for the exported file''s live chart. Defaults to every location and every furnace on Cr%; an empty picked[] means every furnace, which is the chart''s own idiom.';


-- ---------------------------------------------------------------- recipients
CREATE TABLE IF NOT EXISTS report_recipient (
    recipient_id  SERIAL       PRIMARY KEY,
    schedule_id   INTEGER      NOT NULL
                  REFERENCES report_schedule (schedule_id) ON DELETE CASCADE,

    -- Set when the address came from the employee master; NULL when a person
    -- typed it. Not a foreign key: v_employee_master is a VIEW in another
    -- schema, and a recipient must survive the day somebody leaves.
    emp_id        TEXT,
    email         TEXT         NOT NULL,
    display_name  TEXT,

    kind          TEXT         NOT NULL DEFAULT 'to',
    source        TEXT         NOT NULL DEFAULT 'manual',

    active        BOOLEAN      NOT NULL DEFAULT TRUE,
    added_by      TEXT,
    added_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    removed_by    TEXT,
    removed_at    TIMESTAMPTZ,

    CONSTRAINT chk_report_recipient_kind
        CHECK (kind IN ('to', 'cc')),

    CONSTRAINT chk_report_recipient_source
        CHECK (source IN ('master', 'manual')),

    -- Shape only. The DOMAIN ALLOWLIST is enforced by the service, because it
    -- is policy and will change; this is here to keep a row that is not an
    -- address at all out of the table.
    CONSTRAINT chk_report_recipient_email
        CHECK (email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),

    -- The two halves of "removed" cannot disagree. Without this a row can read
    -- active with a removal stamped on it, and the list then depends on which
    -- column the reader happened to trust.
    CONSTRAINT chk_report_recipient_removed
        CHECK (active = (removed_at IS NULL)),

    CONSTRAINT chk_report_recipient_master_has_emp
        CHECK (source <> 'master' OR emp_id IS NOT NULL)
);

-- One LIVE row per address per schedule. Removed rows stay, as many as there
-- are, so somebody added and removed twice keeps both removals.
CREATE UNIQUE INDEX IF NOT EXISTS uq_report_recipient_live
    ON report_recipient (schedule_id, lower(email))
    WHERE active;

CREATE INDEX IF NOT EXISTS ix_report_recipient_schedule
    ON report_recipient (schedule_id, active);

COMMENT ON TABLE  report_recipient IS
    'Who receives each scheduled report. Removal is a flag; the row stays.';
COMMENT ON COLUMN report_recipient.source IS
    'master = address read from v_employee_master; manual = typed by a person.';


-- ----------------------------------------------------------------- the runs
CREATE TABLE IF NOT EXISTS report_run (
    run_id        BIGSERIAL    PRIMARY KEY,
    schedule_id   INTEGER      NOT NULL
                  REFERENCES report_schedule (schedule_id) ON DELETE CASCADE,

    -- The business day the report covers. With the index below, this is the
    -- idempotency key. Not the clock time: a run that starts at 13:59:59 and
    -- one that starts at 14:00:01 are the same day's report.
    run_for       DATE         NOT NULL,

    -- `trigger` is a reserved word in PostgreSQL and would need quoting
    -- everywhere it appeared, so it is spelled out.
    trigger_kind  TEXT         NOT NULL DEFAULT 'schedule',
    status        TEXT         NOT NULL DEFAULT 'running',

    started_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,

    -- What was actually produced and posted. bytes is the assurance that a
    -- real report went out rather than a skeleton: the export inlines ECharts
    -- alone at ~664 KB, so a file of a few kilobytes is a failed render that
    -- succeeded at mailing itself.
    bytes         INTEGER,
    recipients    INTEGER,

    attempt       SMALLINT     NOT NULL DEFAULT 1,
    error         TEXT,
    started_by    TEXT,

    CONSTRAINT chk_report_run_status
        CHECK (status IN ('running', 'sent', 'failed')),

    CONSTRAINT chk_report_run_trigger
        CHECK (trigger_kind IN ('schedule', 'test', 'manual')),

    -- A finished run has a finishing time and an unfinished one does not.
    CONSTRAINT chk_report_run_finished
        CHECK ((status = 'running') = (finished_at IS NULL)),

    -- A failure says why. An empty error on a failed run is a row that proves
    -- only that somebody caught an exception and threw the reason away.
    CONSTRAINT chk_report_run_failed_has_error
        CHECK (status <> 'failed' OR COALESCE(btrim(error), '') <> '')
);

-- IDEMPOTENCY. One scheduled run per report per business day while it is
-- running or has been sent. A failed attempt releases the key so a retry is
-- allowed; a test or manual send never takes it, so pressing Send test does
-- not consume the day's real run.
CREATE UNIQUE INDEX IF NOT EXISTS uq_report_run_scheduled_day
    ON report_run (schedule_id, run_for)
    WHERE trigger_kind = 'schedule' AND status IN ('running', 'sent');

CREATE INDEX IF NOT EXISTS ix_report_run_recent
    ON report_run (schedule_id, started_at DESC);

COMMENT ON TABLE report_run IS
    'Every render-and-post attempt. The unique index is an idempotency key.';


-- --------------------------------------------------------------- permissions
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES
  ('report.email.view', 'Platform', 'See the scheduled report settings',
   'Open the Email Access tab in Access Control: the send time, the window '
   'the report covers, who is on the distribution list, and whether recent '
   'sends succeeded.',
   FALSE, 550),

  ('report.email.manage', 'Platform', 'Manage the scheduled report recipients',
   'Add and remove recipients, change the send time and the opening view, '
   'enable or disable the schedule, and send a test copy. Marked sensitive: '
   'this decides who receives the mine''s production, cost and revenue '
   'figures OUTSIDE the dashboard, where no permission check follows them.',
   TRUE, 551)
ON CONFLICT (code) DO NOTHING;
