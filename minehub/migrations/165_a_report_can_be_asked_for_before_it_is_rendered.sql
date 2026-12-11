-- ===========================================================================
-- 165 · A report can be asked for before it is rendered
-- ===========================================================================
--
-- Migration 150 gave report_run three states: running, sent, failed. They
-- describe a run that the process doing the work started itself, which was
-- true when the only caller was the scheduler.
--
-- It is no longer true. The Send now button lives in the API, and the API
-- CANNOT RENDER: the renderer is Chromium, and Chromium lives in the reporter
-- container precisely so that neither its 400 MB nor its memory spike sits
-- beside the workers serving the dashboard. So the button cannot do the work;
-- it can only ask for it.
--
-- 'queued' is that ask. The API writes the row, the reporter picks it up on
-- its next tick and moves it to 'running'. One state, and it removes the
-- ambiguity that the alternative had: a 'running' row that no process is
-- actually working on is indistinguishable from a worker that died mid-render,
-- and the two need opposite treatment.
--
-- ── WHY THE OTHER TWO CONSTRAINTS MOVE WITH IT ──────────────────────────────
-- chk_report_run_finished reads `(status = 'running') = (finished_at IS NULL)`.
-- A queued row has no finishing time and is not running, so it would violate a
-- CHECK that has nothing to say about it. The rule it was written to express
-- is "a row that has not finished has no finishing time" — queued joins
-- running on the unfinished side.
--
-- And the idempotency index must count a queued run as holding the day.
-- Otherwise two presses of the button a second apart both queue, and the mine's
-- figures go out twice — which is the single thing that index exists to stop.
--
-- ── NUMBERING ───────────────────────────────────────────────────────────────
-- 162 is the highest on disk and the highest recorded. 163 and 164 are left
-- free deliberately: three workstreams have been numbering at once and every
-- number from 146 to 156 already names more than one file. See CLAUDE.md.
--
-- Safe to run twice: every statement is guarded.

SET LOCAL search_path = minehub, public;
SET lock_timeout = '5s';

-- report_run was created by migration 150 and is new; it holds few rows and
-- nothing reads it in a hot path, so this ALTER takes its ACCESS EXCLUSIVE lock
-- and releases it immediately. lock_timeout is set above regardless — a queued
-- exclusive lock blocks every reader behind it, and five seconds of waiting
-- costs nothing while fifty can take a table down.

ALTER TABLE report_run DROP CONSTRAINT IF EXISTS chk_report_run_status;
ALTER TABLE report_run ADD  CONSTRAINT chk_report_run_status
    CHECK (status IN ('queued', 'running', 'sent', 'failed'));

ALTER TABLE report_run DROP CONSTRAINT IF EXISTS chk_report_run_finished;
ALTER TABLE report_run ADD  CONSTRAINT chk_report_run_finished
    CHECK ((status IN ('queued', 'running')) = (finished_at IS NULL));

-- THE IDEMPOTENCY KEY, widened to cover the ask as well as the work.
--
-- A scheduled run is identified by (schedule, business day). A row in any
-- state that is still on its way to being sent holds that day; only 'failed'
-- releases it, which is what makes a retry possible without making a
-- double-send possible.
DROP INDEX IF EXISTS uq_report_run_scheduled_day;
CREATE UNIQUE INDEX IF NOT EXISTS uq_report_run_scheduled_day
    ON report_run (schedule_id, run_for)
    WHERE trigger_kind = 'schedule'
      AND status IN ('queued', 'running', 'sent');

-- A MANUAL SEND IS ALSO ONE AT A TIME, which migration 150 did not need to say
-- because nothing could ask for one. Two people pressing Send now within a few
-- seconds of each other is ordinary; two renders of the same report running at
-- once is not. A separate partial index rather than a widened one, so a manual
-- send never consumes the schedule's own key — pressing the button at 10:29
-- must not cancel the 10:30 send.
CREATE UNIQUE INDEX IF NOT EXISTS uq_report_run_manual_open
    ON report_run (schedule_id, run_for)
    WHERE trigger_kind = 'manual' AND status IN ('queued', 'running');

COMMENT ON COLUMN report_run.status IS
    'queued (asked for, not yet picked up) · running (a renderer has it) · sent · failed. Only failed releases the day.';
