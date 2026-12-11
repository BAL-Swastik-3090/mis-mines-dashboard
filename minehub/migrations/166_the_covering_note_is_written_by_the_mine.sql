-- ===========================================================================
-- 166 · The covering note is written by the mine, not by the code
-- ===========================================================================
--
-- The first scheduled Executive Summary went out on 10 December 2026 with a
-- covering note hard-coded in report_runner.py. It was accurate and it read
-- like a system notice. This report goes to every department head and to the
-- Mines Head, and a note to them is the mine's own words, not a developer's.
--
-- So the subject line and the body become settings. report_schedule already
-- carried `subject`; this adds the body beside it, and says in both their
-- COMMENTs what the placeholders are.
--
-- ── WHY A TEMPLATE AND NOT JUST TEXT ────────────────────────────────────────
-- The note has to name the period it covers, and the period changes every day.
-- Text alone would be written once in December and still say December in
-- March -- a covering note that contradicts its own attachment, which is worse
-- than no note. The placeholders below are substituted at send time:
--
--     {period}        1 Dec to 9 Dec 2026
--     {from}          1 Dec 2026
--     {to}            9 Dec 2026
--     {report}        Executive Summary
--     {generated_at}  10 Dec 2026 11:15
--
-- UNKNOWN PLACEHOLDERS ARE REFUSED when the setting is saved, not silently
-- passed through. `{perod}` left in a sent mail is a typo every head of
-- department reads; refusing it at the screen is one person seeing an error
-- message.
--
-- ── NULL MEANS THE BUILT-IN WORDING ─────────────────────────────────────────
-- Not empty, and not a copy of the default text frozen into the row. A default
-- copied into the database on day one can never be improved -- every later fix
-- to the wording would reach only mines that had never touched it. NULL means
-- "the mine has not written its own", and the code supplies the current
-- default. The moment somebody edits it, their words win for ever.
--
-- ── NUMBERING ───────────────────────────────────────────────────────────────
-- 165 is the highest on disk and recorded, and is this feature's own. 163 and
-- 164 remain free for the other workstreams. See CLAUDE.md on the eleven
-- numbers that already name more than one file.
--
-- Safe to run twice: every statement is guarded.

SET LOCAL search_path = minehub, public;
SET lock_timeout = '5s';

-- report_schedule holds ONE row. The ACCESS EXCLUSIVE lock this takes is over
-- in microseconds, and lock_timeout above means it fails cleanly rather than
-- queueing every reader behind it if something else is holding the table.
ALTER TABLE report_schedule ADD COLUMN IF NOT EXISTS body_html TEXT;

-- A body that is present must actually say something. An empty string is not
-- "use the default" -- NULL is -- and a mail with a blank covering note and a
-- 1 MB attachment looks like a mistake or a phish.
ALTER TABLE report_schedule DROP CONSTRAINT IF EXISTS chk_report_schedule_body;
ALTER TABLE report_schedule ADD  CONSTRAINT chk_report_schedule_body
    CHECK (body_html IS NULL OR btrim(body_html) <> '');

-- The same rule for the subject, which has been nullable since 150 and never
-- had it. A mail with no subject is filed by nobody.
ALTER TABLE report_schedule DROP CONSTRAINT IF EXISTS chk_report_schedule_subject;
ALTER TABLE report_schedule ADD  CONSTRAINT chk_report_schedule_subject
    CHECK (subject IS NULL OR btrim(subject) <> '');

COMMENT ON COLUMN report_schedule.body_html IS
    'The covering note, as HTML. NULL = the built-in wording. Placeholders: {period} {from} {to} {report} {generated_at}.';
COMMENT ON COLUMN report_schedule.subject IS
    'The subject line. NULL = the built-in wording. Same placeholders as body_html.';
