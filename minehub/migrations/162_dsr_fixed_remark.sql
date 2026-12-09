-- 162 · Daily Shift Report — the sheet's fixed remark
-- ===========================================================================
--
-- The mine's Daily Shift Report carries one REMARKS:- line under the sheet,
-- and it is the same line on every shift. The form showed an empty box with
-- that line as a grey hint, so it was typed again (or not at all) each shift.
--
-- dsr_setting   one row per setting of the report, by key. This migration
--               seeds 'fixed_remark' with the line as the mine's sheet has it.
--               The form shows it under every shift and the Excel download
--               prints it; dsr.manage changes it from the portal (Lists →
--               Remark). Nothing is hard-coded in the application.
--
-- Nothing here touches any other section's table. dsr_report.remarks is left
-- as it is.
--
-- Safe to run twice. No BEGIN / COMMIT: it can be rehearsed in a transaction.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

CREATE TABLE IF NOT EXISTS dsr_setting (
    setting_key  varchar(60)   PRIMARY KEY,
    value        text          NOT NULL,
    entry_id     varchar(50)   NOT NULL,
    entry_date   timestamptz   NOT NULL DEFAULT now(),
    updated_at   timestamptz   NOT NULL DEFAULT now(),
    updated_by   varchar(50),
    CONSTRAINT ck_dsr_setting_key CHECK (btrim(setting_key) <> '')
);

INSERT INTO dsr_setting (setting_key, value, entry_id)
VALUES ('fixed_remark',
        'Mining operation hampered due to previous shift heavy rainfall, slippery & muddy haul road condition.',
        'MIGRATION_162')
ON CONFLICT (setting_key) DO NOTHING;
