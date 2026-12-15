-- 196 · Daily Shift Report — room for the old shift-log form's history
-- ===========================================================================
--
-- The Daily Shift Report replaced the old IMOS shift-log entry form
-- (MySQL balcorpdb.mines_tipper_details) on 10 December 2026. Its history,
-- July - 9 December 2026, is copied into the dsr_* tables by
-- minehub/backfill_dsr_from_tipper_details.py so that OEE and LCM can read
-- one source. Two things the old form held have no home in the dsr tables:
--
-- dsr_unit_shift.entered_run_hours
--   The old form took running hours as a typed figure. For every dumper row
--   (about 6,700 of them) it is the ONLY running figure — dumpers had no OMR /
--   CMR in that form — and for about 100 machine rows it differs from
--   CMR - OMR. run_hours is generated from the meters, so it cannot hold it.
--   NULL on every row entered in the Daily Shift Report itself.
--
-- dsr_unit_shift.entered_deviation_hours
--   Likewise the deviation as the old form stored it, so the history reads
--   exactly as the dashboards showed it. NULL on Daily Shift Report rows,
--   where deviation is shift hours - run hours, worked out.
--
-- dsr_material_column.shift_log_column for BOULDER_DUMPER = 'boulder'
--   The old form had one boulder column for every unit. In the Daily Shift
--   Report it is BOULDER/RH for equipment and BOULDER (195) for dumpers, so
--   the dumper column is told which old column it continues. Only the
--   backfill reads shift_log_column; the form does not.
--
-- Nothing else is changed. Both columns are nullable with no default, so the
-- ALTER is a catalogue change only (no table rewrite). Idempotent.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

ALTER TABLE dsr_unit_shift ADD COLUMN IF NOT EXISTS entered_run_hours       numeric(5,2);
ALTER TABLE dsr_unit_shift ADD COLUMN IF NOT EXISTS entered_deviation_hours numeric(5,2);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_dsr_unit_shift_entered_hours') THEN
        ALTER TABLE dsr_unit_shift ADD CONSTRAINT ck_dsr_unit_shift_entered_hours
            CHECK ((entered_run_hours IS NULL OR entered_run_hours >= 0)
               AND (entered_deviation_hours IS NULL OR entered_deviation_hours >= 0));
    END IF;
END $$;

COMMENT ON COLUMN dsr_unit_shift.entered_run_hours IS
    'Running hours as typed in the old shift-log form (mines_tipper_details), for rows copied from it. NULL on rows entered in the Daily Shift Report, where run_hours (CMR - OMR) is the figure.';
COMMENT ON COLUMN dsr_unit_shift.entered_deviation_hours IS
    'Deviation hours as stored by the old shift-log form, for rows copied from it. NULL on Daily Shift Report rows.';

UPDATE dsr_material_column SET shift_log_column = 'boulder'
 WHERE column_code = 'BOULDER_DUMPER' AND shift_log_column IS NULL;
