-- 152 · Daily Shift Report
-- ===========================================================================
--
-- The mine's "Daily Shift Report" workbook, one sheet per shift, gets a form in
-- the Daily Entry Hub and somewhere to land. The sheet has three blocks:
--
--   EQUIPMENT   one row per machine: party, opening / closing hour meter
--               (OMR / CMR), location, type of work, what it moved (ORE, LG,
--               OB, SILT, BOULDER/RH, TAILING, FEED TO COBP) and where the
--               hours it did not run went (23 loss heads, LATE START to OTHER);
--   DUMPERS     one row per dumper: OMR / CMR and what it carried;
--   REMARKS     the shift's remark, with the shift incharge at the top.
--
-- It is the same record the IMOS shift log keeps in MySQL mines_tipper_details,
-- which the LCM, OEE and Six Sigma read. Nothing here reads, writes or replaces
-- that table: this form runs beside it. The view at the end lays the data out
-- by the shift log's own column names, so a later, separate decision can point
-- those screens here.
--
-- ── STORED LONG, NOT WIDE ──────────────────────────────────────────────────
-- The workbook (and mines_tipper_details) is one wide row per machine with a
-- column per material and per loss head, every value text. Here a figure is a
-- row: (shift, machine, material) -> trips and (shift, machine, loss head) ->
-- hours, typed numbers with CHECKs. A new loss head or material is a row in a
-- master below, not a new column, and every dashboard query is a GROUP BY.
--
-- ── WHAT IS DATA, NOT CODE ─────────────────────────────────────────────────
--   dsr_unit             the machines and dumpers on the sheet, in its order.
--                        Seeded from the workbook; added, renamed and retired
--                        from the portal (the fleet changes month to month).
--   dsr_material_column  the material columns, each tied to the portal's
--                        material master and to its shift-log column.
--   dsr_loss_column      the loss-head columns, keyed by the shift-log column
--                        name the LCM settings (lcm_loss_head_setting) use, so
--                        controllability and owner come from the LCM as dated.
--   Shift length is not typed anywhere: it is the shift calendar's
--   planned_hours, captured on the report when it is first saved.
--
-- ── A BLANK CELL IS NOT A ZERO ─────────────────────────────────────────────
-- As in the hourly report (146): a cell never typed has no row; a typed 0 is
-- a row.
--
-- Idempotent; no transaction control of its own (rehearse inside one and roll
-- back). NOT APPLIED. Apply with a DBA role in the usual way; nobody is put in
-- the new role.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── the machines and dumpers on the sheet ─────────────────────────────────
CREATE TABLE IF NOT EXISTS dsr_unit (
    unit_id         bigserial    PRIMARY KEY,
    section         varchar(10)  NOT NULL,
    party           varchar(60),
    name            varchar(80)  NOT NULL,
    -- The name the IMOS shift log (mines_tipper_details.equipment_name) uses,
    -- where it is known; the compatibility view reports under it.
    name_shift_log  varchar(80),
    asset_id        bigint       REFERENCES asset (asset_id),
    oee_equip_id    integer      REFERENCES oee_equip_master (id),
    sort_order      integer      NOT NULL DEFAULT 100,
    is_active       boolean      NOT NULL DEFAULT TRUE,
    entry_id        varchar(50)  NOT NULL,
    entry_date      timestamptz  NOT NULL DEFAULT now(),
    updated_at      timestamptz  NOT NULL DEFAULT now(),
    updated_by      varchar(50),
    CONSTRAINT ck_dsr_unit_section CHECK (section IN ('EQUIPMENT', 'DUMPER')),
    CONSTRAINT ck_dsr_unit_name    CHECK (btrim(name) <> ''),
    CONSTRAINT ck_dsr_unit_party   CHECK (party IS NULL OR btrim(party) <> '')
);
-- The workbook has DRILL-1 under BAL and under SIDHIVINAYAK: two machines, so
-- the party is part of a machine's identity.
CREATE UNIQUE INDEX IF NOT EXISTS ux_dsr_unit_name
    ON dsr_unit (section, lower(btrim(COALESCE(party, ''))), lower(btrim(name)));

-- ── the material columns ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dsr_material_column (
    column_code           varchar(30)  PRIMARY KEY,
    label                 varchar(60)  NOT NULL,
    material_category_id  bigint       REFERENCES material_category (material_category_id),
    material_id           bigint       REFERENCES material (material_id),
    shift_log_column      varchar(60),
    uom                   varchar(10)  NOT NULL DEFAULT 'TRIPS',
    for_equipment         boolean      NOT NULL DEFAULT TRUE,
    for_dumper            boolean      NOT NULL DEFAULT TRUE,
    sort_order            integer      NOT NULL,
    is_active             boolean      NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_dsr_material_column_where CHECK (for_equipment OR for_dumper)
);

-- ── the loss-head columns ─────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dsr_loss_column (
    column_code  varchar(60)  PRIMARY KEY,   -- the shift-log / LCM column name
    label        varchar(80)  NOT NULL,      -- as the sheet prints it
    sort_order   integer      NOT NULL,
    is_active    boolean      NOT NULL DEFAULT TRUE
);

-- ── one shift's report ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dsr_report (
    report_date     date          NOT NULL,
    shift_code      varchar(10)   NOT NULL,
    shift_hours     numeric(4,2)  NOT NULL,
    shift_incharge  varchar(120),
    remarks         text,
    entry_id        varchar(50)   NOT NULL,
    entry_date      timestamptz   NOT NULL DEFAULT now(),
    updated_at      timestamptz   NOT NULL DEFAULT now(),
    updated_by      varchar(50),
    PRIMARY KEY (report_date, shift_code),
    CONSTRAINT ck_dsr_report_hours CHECK (shift_hours > 0 AND shift_hours <= 24)
);

-- ── one machine (or dumper) in one shift ──────────────────────────────────
CREATE TABLE IF NOT EXISTS dsr_unit_shift (
    report_date  date           NOT NULL,
    shift_code   varchar(10)    NOT NULL,
    unit_id      bigint         NOT NULL REFERENCES dsr_unit (unit_id),
    party        varchar(60),
    omr          numeric(12,1),
    cmr          numeric(12,1),
    -- CMR - OMR: the hours the meter ran (the sheet's R/H).
    run_hours    numeric(12,1)  GENERATED ALWAYS AS (cmr - omr) STORED,
    location     varchar(120),
    work_type    varchar(200),
    remark       text,
    entry_id     varchar(50)    NOT NULL,
    entry_date   timestamptz    NOT NULL DEFAULT now(),
    updated_at   timestamptz    NOT NULL DEFAULT now(),
    updated_by   varchar(50),
    PRIMARY KEY (report_date, shift_code, unit_id),
    FOREIGN KEY (report_date, shift_code) REFERENCES dsr_report (report_date, shift_code),
    CONSTRAINT ck_dsr_unit_shift_meter CHECK (omr IS NULL OR cmr IS NULL OR cmr >= omr),
    CONSTRAINT ck_dsr_unit_shift_omr   CHECK (omr IS NULL OR omr >= 0)
);
CREATE INDEX IF NOT EXISTS idx_dsr_unit_shift_unit ON dsr_unit_shift (unit_id, report_date);

-- ── what it moved ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dsr_material (
    report_date  date           NOT NULL,
    shift_code   varchar(10)    NOT NULL,
    unit_id      bigint         NOT NULL REFERENCES dsr_unit (unit_id),
    column_code  varchar(30)    NOT NULL REFERENCES dsr_material_column (column_code),
    qty          numeric(10,2)  NOT NULL,
    entry_id     varchar(50)    NOT NULL,
    entry_date   timestamptz    NOT NULL DEFAULT now(),
    updated_at   timestamptz    NOT NULL DEFAULT now(),
    updated_by   varchar(50),
    PRIMARY KEY (report_date, shift_code, unit_id, column_code),
    FOREIGN KEY (report_date, shift_code) REFERENCES dsr_report (report_date, shift_code),
    CONSTRAINT ck_dsr_material_qty CHECK (qty >= 0 AND qty <= 9999)
);
CREATE INDEX IF NOT EXISTS idx_dsr_material_col ON dsr_material (column_code, report_date);

-- ── where the hours it did not run went ───────────────────────────────────
CREATE TABLE IF NOT EXISTS dsr_loss (
    report_date  date          NOT NULL,
    shift_code   varchar(10)   NOT NULL,
    unit_id      bigint        NOT NULL REFERENCES dsr_unit (unit_id),
    column_code  varchar(60)   NOT NULL REFERENCES dsr_loss_column (column_code),
    hours        numeric(5,2)  NOT NULL,
    entry_id     varchar(50)   NOT NULL,
    entry_date   timestamptz   NOT NULL DEFAULT now(),
    updated_at   timestamptz   NOT NULL DEFAULT now(),
    updated_by   varchar(50),
    PRIMARY KEY (report_date, shift_code, unit_id, column_code),
    FOREIGN KEY (report_date, shift_code) REFERENCES dsr_report (report_date, shift_code),
    CONSTRAINT ck_dsr_loss_hours CHECK (hours >= 0 AND hours <= 24)
);
CREATE INDEX IF NOT EXISTS idx_dsr_loss_col ON dsr_loss (column_code, report_date);

-- ── the log ───────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dsr_log (
    log_id       bigserial    PRIMARY KEY,
    report_date  date,
    shift_code   varchar(10),
    unit_id      bigint,
    field        varchar(80)  NOT NULL,   -- OMR, CMR, LOCATION, ... MAT:ORE, LOSS:tiffin, UNIT
    action       varchar(10)  NOT NULL,
    old_value    text,
    new_value    text,
    entry_id     varchar(50)  NOT NULL,
    entry_date   timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT ck_dsr_log_action CHECK (action IN ('INSERT', 'UPDATE', 'DELETE'))
);
CREATE INDEX IF NOT EXISTS idx_dsr_log_shift ON dsr_log (report_date, shift_code, entry_date DESC);

-- ── seed: the workbook's material columns ─────────────────────────────────
-- Tied to the portal's masters by code, and to the shift log's own columns.
INSERT INTO dsr_material_column
       (column_code, label, material_category_id, material_id, shift_log_column, for_equipment, for_dumper, sort_order)
SELECT v.code, v.label,
       (SELECT material_category_id FROM material_category WHERE code = v.cat),
       (SELECT material_id FROM material WHERE code = v.mat),
       v.log_col, v.eq, v.dmp, v.so
  FROM (VALUES
    ('ORE',        'ORE',                 'ORE',        NULL,          'ore_quantity',  TRUE,  TRUE,  10),
    ('LG',         'LG',                  'ORE',        'ORE-LG',      'lg_quantity',   TRUE,  TRUE,  20),
    ('OB',         'OB',                  'OVERBURDEN', 'OVERBURDEN',  'ob_quantity',   TRUE,  TRUE,  30),
    ('SILT',       'SILT',                'SILT',       NULL,          'silt_quantity', TRUE,  TRUE,  40),
    ('BOULDER',    'BOULDER/RH',          'REHANDLING', NULL,          'boulder',       TRUE,  FALSE, 50),
    ('REHANDLING', 'REHANDLING MATERIAL', 'REHANDLING', 'REHANDLING',  NULL,            FALSE, TRUE,  55),
    ('TAILING',    'TAILING',             'COB',        'COB-TAILING', 'tailing',       TRUE,  TRUE,  60),
    ('FEED_COBP',  'FEED TO COBP',        'COB',        NULL,          'feed_to_cobp',  TRUE,  TRUE,  70)
  ) AS v(code, label, cat, mat, log_col, eq, dmp, so)
ON CONFLICT (column_code) DO NOTHING;

-- ── seed: the workbook's loss-head columns, in its order ──────────────────
INSERT INTO dsr_loss_column (column_code, label, sort_order)
VALUES
  ('late_start',           'LATE START',                                  10),
  ('tiffin',               'TIFFIN',                                      20),
  ('breakdown',            'BREAK DOWN',                                  30),
  ('maintenance',          'MAINTENANCE',                                 40),
  ('hsd_shortage',         'H.S.D SHORTAGE',                              50),
  ('strike',               'STRIKE',                                      60),
  ('idle_requ_basic',      'IDLE REQU BASIC',                             70),
  ('safety_talk',          'SAFETY TALK',                                 80),
  ('dump_jam',             'DUMP JAM',                                    90),
  ('lmv_availability',     'LMV UNAVAILABILITY',                         100),
  ('illumination_problem', 'ILLUMINATION PROBLEM',                       110),
  ('absence_operator',     'ABSENCE OF OPERATOR',                        120),
  ('idle',                 'IDLE (NO WORK)',                             130),
  ('tipper_shortage',      'TIPPER SHORTAGE',                            140),
  ('early_close',          'EARLY CLOSE',                                150),
  ('not_operation',        'NOT IN OPERATION',                           160),
  ('rain_slippery',        'RAIN & SLIPPERY PROBLEM',                    170),
  ('trains_truck',         'TRANS. TRUCK JAM',                           180),
  ('imfa_blasting',        'IMFA BLASTING / BAL BLASTING / JINDAL BLASTING', 190),
  ('face_preparation',     'FACE PREPARATION',                           200),
  ('job_allocation',       'JOB ALLOCATION',                             210),
  ('idle_safety',          'IDLE DUE TO SAFETY POINT OF VIEW',           220),
  ('other',                'OTHER',                                      230)
ON CONFLICT (column_code) DO NOTHING;

-- ── seed: the workbook's machines and dumpers, in its order ───────────────
-- name_shift_log only where the shift log uses that exact name; the rest is
-- filled from the portal once known.
INSERT INTO dsr_unit (section, party, name, name_shift_log, sort_order, entry_id)
SELECT v.section, v.party, v.name, v.log_name, v.so, 'migration-152'
  FROM (VALUES
    ('EQUIPMENT', 'BAL',          'TATA-470(2)',      'TATA-470(2)',      10),
    ('EQUIPMENT', 'BAL',          'TATA-470(7)',      'TATA-470(7)',      20),
    ('EQUIPMENT', 'BAL',          'TATA-450(1)',      'TATA-450(1)',      30),
    ('EQUIPMENT', 'BAL',          'TATA-370(4)',      'TATA-370(4)',      40),
    ('EQUIPMENT', 'BAL',          'TATA-370(5)',      'TATA-370(5)',      50),
    ('EQUIPMENT', 'BAL',          'TATA-220(8)',      'TATA-220(8)',      60),
    ('EQUIPMENT', 'BAL',          'EV 1',             'EV 1',             70),
    ('EQUIPMENT', 'BAL',          'EV 2',             'EV 2',             80),
    ('EQUIPMENT', 'BAL',          'EV GRADER',        'EV GRADER',        90),
    ('EQUIPMENT', 'BAL',          'EV LOADER',        'EV LOADER',       100),
    ('EQUIPMENT', 'DASHMESH',     'TATA-200 BREAKER', 'TATA-200 BREAKER', 110),
    ('EQUIPMENT', 'DASHMESH',     'TATA-210',         'TATA-210',        120),
    ('EQUIPMENT', 'DASHMESH',     'TATA-350(1)',      'TATA-350(1)',     130),
    ('EQUIPMENT', 'DASHMESH',     'TATA-210(1)',      NULL,              140),
    ('EQUIPMENT', 'SANY',         'SANY-2',           'SANY-2',          150),
    ('EQUIPMENT', 'BAL',          'JCB 3DX',          'JCB 3DX',         160),
    ('EQUIPMENT', 'BAL',          'CAT DOZER',        NULL,              170),
    ('EQUIPMENT', 'BAL',          'JCB TELE HANDLER', 'JCB TELE HANDLER', 180),
    ('EQUIPMENT', 'BAL',          'CAT GRADER',       'CAT GRADER',      190),
    ('EQUIPMENT', 'BAL',          'CAT-320',          NULL,              200),
    ('EQUIPMENT', 'BAL',          'DRILL-1',          'DRILL-1',         210),
    ('EQUIPMENT', 'BAL',          'DRILL-2',          NULL,              220),
    ('EQUIPMENT', 'BAL',          'LOADER',           'LOADER',          230),
    ('EQUIPMENT', 'BAL',          'BEML D-80',        NULL,              240),
    ('EQUIPMENT', 'SIDHIVINAYAK', 'DRILL-1',          NULL,              250),
    ('EQUIPMENT', 'SIDHIVINAYAK', 'DRILL-2',          NULL,              260),
    ('DUMPER', NULL, 'MAN 11', 'MAN-11',  10), ('DUMPER', NULL, 'MAN 14', 'MAN-14',  20),
    ('DUMPER', NULL, 'MAN 18', 'MAN-18',  30), ('DUMPER', NULL, 'MAN 20', 'MAN-20',  40),
    ('DUMPER', NULL, 'MAN 43', 'MAN-43',  50), ('DUMPER', NULL, 'MAN 49', 'MAN-49',  60),
    ('DUMPER', NULL, 'MAN 50', 'MAN-50',  70), ('DUMPER', NULL, 'MAN 51', 'MAN-51',  80),
    ('DUMPER', NULL, 'MAN 52', 'MAN-52',  90), ('DUMPER', NULL, 'MAN 53', 'MAN-53', 100),
    ('DUMPER', NULL, 'MAN 54', 'MAN-54', 110), ('DUMPER', NULL, 'MAN 55', 'MAN-55', 120),
    ('DUMPER', NULL, 'MAN 56', 'MAN-56', 130), ('DUMPER', NULL, 'MAN 57', 'MAN-57', 140),
    ('DUMPER', NULL, 'MAN 58', 'MAN-58', 150), ('DUMPER', NULL, 'MAN 65', 'MAN-65', 160),
    ('DUMPER', NULL, 'MAN 66', 'MAN-66', 170), ('DUMPER', NULL, 'MAN 67', 'MAN-67', 180),
    ('DUMPER', NULL, 'MAN 69', 'MAN-69', 190), ('DUMPER', NULL, 'MAN 71', 'MAN-71', 200),
    ('DUMPER', NULL, 'MAN 72', 'MAN-72', 210), ('DUMPER', NULL, 'MAN 74', 'MAN-74', 220),
    ('DUMPER', NULL, 'MAN 75', 'MAN-75', 230), ('DUMPER', NULL, 'MAN 77', 'MAN-77', 240),
    ('DUMPER', NULL, 'MAN 80', 'MAN-80', 250), ('DUMPER', NULL, 'MAN 81', 'MAN-81', 260),
    ('DUMPER', NULL, 'OD 34 X 5001',  NULL, 270), ('DUMPER', NULL, 'OD 02 CZ 6336', NULL, 280),
    ('DUMPER', NULL, 'OD 07 AY 0381', NULL, 290), ('DUMPER', NULL, 'OD 07 AZ 8868', NULL, 300),
    ('DUMPER', NULL, 'OD 29 N 4323',  NULL, 310), ('DUMPER', NULL, 'OD 19 U 0886',  NULL, 320),
    ('DUMPER', NULL, 'OD 18 L 4794',  NULL, 330), ('DUMPER', NULL, 'OD 18 L 3779',  NULL, 340),
    ('DUMPER', NULL, 'OD 18 L 2845',  NULL, 350), ('DUMPER', NULL, 'OD 18 L 2809',  NULL, 360),
    ('DUMPER', NULL, 'OD 18 L 8680',  NULL, 370), ('DUMPER', NULL, 'OD 18 L 2960',  NULL, 380),
    ('DUMPER', NULL, 'OD 18 P 0671',  NULL, 390), ('DUMPER', NULL, 'OD 18 P 0517',  NULL, 400),
    ('DUMPER', NULL, 'JH 02 BN 3983', NULL, 410), ('DUMPER', NULL, 'JH 02 BY 2501', NULL, 420),
    ('DUMPER', NULL, 'JH 02 BY 8672', NULL, 430), ('DUMPER', NULL, 'JH 02 BY 3599', NULL, 440),
    ('DUMPER', NULL, 'EV TIPPER',     NULL, 450)
  ) AS v(section, party, name, log_name, so)
 -- A unit seeded without a party may since have been given one (the MAN
 -- dumpers, just below): it is the same unit, not a new one.
 WHERE NOT EXISTS (
       SELECT 1 FROM dsr_unit x
        WHERE x.section = v.section AND lower(btrim(x.name)) = lower(btrim(v.name))
          AND (v.party IS NULL OR lower(btrim(COALESCE(x.party, ''))) = lower(btrim(v.party))))
ON CONFLICT DO NOTHING;

-- MAN dumpers are BAL's own: the portal's asset master says so.
UPDATE dsr_unit u
   SET party = 'BAL', updated_at = now(), updated_by = 'migration-152'
  FROM asset a
 WHERE u.section = 'DUMPER' AND u.party IS NULL AND u.name_shift_log IS NOT NULL
   AND upper(a.fleet_code) = upper(u.name_shift_log) AND a.ownership = 'OWN';

-- Link each to the portal's asset and OEE masters by the shift-log name.
UPDATE dsr_unit u SET asset_id = a.asset_id
  FROM asset a
 WHERE u.asset_id IS NULL AND u.name_shift_log IS NOT NULL
   AND upper(a.fleet_code) = upper(u.name_shift_log);
UPDATE dsr_unit u SET oee_equip_id = m.id
  FROM oee_equip_master m
 WHERE u.oee_equip_id IS NULL AND u.name_shift_log IS NOT NULL
   AND upper(btrim(m.name_shift_log)) = upper(btrim(u.name_shift_log));

-- ── a long view for dashboards, under the shift log's column names ────────
CREATE OR REPLACE VIEW v_dsr_long AS
    SELECT s.report_date, s.shift_code, u.section, COALESCE(s.party, u.party) AS party,
           u.unit_id, u.name AS unit_name, u.name_shift_log,
           'MATERIAL'::text AS kind, m.column_code AS item, c.shift_log_column AS shift_log_column,
           c.uom, m.qty AS value
      FROM dsr_material m
      JOIN dsr_unit_shift s USING (report_date, shift_code, unit_id)
      JOIN dsr_unit u USING (unit_id)
      JOIN dsr_material_column c USING (column_code)
    UNION ALL
    SELECT l.report_date, l.shift_code, u.section, COALESCE(s.party, u.party),
           u.unit_id, u.name, u.name_shift_log,
           'LOSS_HOURS', l.column_code, l.column_code, 'HR', l.hours
      FROM dsr_loss l
      JOIN dsr_unit_shift s USING (report_date, shift_code, unit_id)
      JOIN dsr_unit u USING (unit_id)
    UNION ALL
    SELECT s.report_date, s.shift_code, u.section, COALESCE(s.party, u.party),
           u.unit_id, u.name, u.name_shift_log,
           'RUN_HOURS', 'run_hours', 'running_hours', 'HR', s.run_hours
      FROM dsr_unit_shift s
      JOIN dsr_unit u USING (unit_id)
     WHERE s.run_hours IS NOT NULL;

-- ── permissions and the role ──────────────────────────────────────────────
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES
  ('dsr.view', 'Operations', 'Read the daily shift report',
   'See a shift''s equipment hours, material handled, loss hours and dumper trips.', FALSE, 523),
  ('dsr.edit', 'Operations', 'Enter the daily shift report',
   'Type a shift''s hour-meter readings, material handled, loss hours and dumper trips.', FALSE, 524),
  ('dsr.manage', 'Operations', 'Manage the daily shift report''s machine list',
   'Add, rename, reorder and retire the machines and dumpers on the sheet.', FALSE, 525)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role (code, name, description, is_system, status, created_by)
VALUES ('ENTRY_DSR', 'Entry · Daily Shift Report',
        'File the daily shift report: equipment hours, material handled, loss hours and dumper trips.',
        FALSE, 'ACTIVE', 'migration-152')
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-152'
  FROM role r, permission p
 WHERE (r.code = 'ENTRY_DSR' AND p.code IN ('dsr.view', 'dsr.edit'))
    OR (r.code = 'MANAGEMENT' AND p.code IN ('dsr.view', 'dsr.edit', 'dsr.manage'))
ON CONFLICT DO NOTHING;

UPDATE role SET group_code = 'DAILY_DATA_ENTRY'
 WHERE code = 'ENTRY_DSR'
   AND group_code IS DISTINCT FROM 'DAILY_DATA_ENTRY';
