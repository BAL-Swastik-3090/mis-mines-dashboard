-- 146 · Hourly production report
-- RENUMBERED 140 -> 146 on 2026-12-05: the developer's branch took 140, 142 and 143
-- for other changes. This file was applied to the shared database under its old
-- number, so rows it wrote there carry 'migration-140'. It is idempotent: running
-- it again changes nothing.
-- ===========================================================================
--
-- The mine keeps an hourly production report as a workbook, one sheet per
-- day ("Hourly production Report.xlsx"): working points across the top, the
-- hours of the day down the side, a trip count in each cell, a remark and
-- the KAM in charge against each hour, and shift sub-totals underneath. This
-- gives that sheet a form in the Daily Entry Hub and somewhere to land.
--
-- ── FOUR TABLES AND A LOG ──────────────────────────────────────────────────
--   mines_hourly_slot   the rows of the sheet: 24 hourly slots and the five
--                       overlapping mid-day slots the workbook also records.
--                       Data, not code -- the screen draws whatever is here.
--   mines_hourly_point  the columns: a working point is where (a portal
--                       location, optional), at what bench (mRL, free text as
--                       Geology writes it -- see 136) and what was moved (a
--                       portal material category). The workbook's columns
--                       change from day to day, so points are added from the
--                       form and retired, never deleted.
--   mines_hourly_trip   one cell: trips at a point in a slot on a day. A cell
--                       never typed has no row; a typed 0 is a row.
--   mines_hourly_note   the remark and the KAM against a slot on a day.
--   mines_hourly_log    every change, with the value before and after.
--
-- ── WHY THE SHIFTS ARE ON THE SLOT AND NOT READ FROM shift_calendar ────────
-- shift_calendar says A runs 06:00-14:00. The mine's hourly sheet runs A from
-- 05:00 to 13:00, B 13:00-21:00 and C 21:00-05:00, and every one of its 22
-- November sheets sums its shifts that way. The slot carries the grouping the
-- sheet actually uses; if the mine confirms the calendar is right instead,
-- it is an UPDATE of shift_group here, not a code change.
--
-- Nothing is seeded into the points: which columns the mine reports is the
-- mine's answer, added from the form.
--
-- NOT APPLIED. Apply with a DBA role in the usual way; nobody is put in the
-- new role.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── slots ─────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_hourly_slot (
    slot_code    varchar(10)  PRIMARY KEY,
    label        varchar(40)  NOT NULL,
    start_time   time         NOT NULL,
    end_time     time         NOT NULL,
    shift_group  varchar(10)  NOT NULL,
    sort_order   smallint     NOT NULL,
    is_active    boolean      NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_mines_hourly_slot_group CHECK (shift_group IN ('A', 'B', 'C', 'MID'))
);

INSERT INTO mines_hourly_slot (slot_code, label, start_time, end_time, shift_group, sort_order)
VALUES
  ('H05', '5–6 AM',   '05:00', '06:00', 'A',  10), ('H06', '6–7 AM',   '06:00', '07:00', 'A',  20),
  ('H07', '7–8 AM',   '07:00', '08:00', 'A',  30), ('H08', '8–9 AM',   '08:00', '09:00', 'A',  40),
  ('H09', '9–10 AM',  '09:00', '10:00', 'A',  50), ('H10', '10–11 AM', '10:00', '11:00', 'A',  60),
  ('H11', '11–12 AM', '11:00', '12:00', 'A',  70), ('H12', '12–1 PM',  '12:00', '13:00', 'A',  80),
  ('H13', '1–2 PM',   '13:00', '14:00', 'B',  90), ('H14', '2–3 PM',   '14:00', '15:00', 'B', 100),
  ('H15', '3–4 PM',   '15:00', '16:00', 'B', 110), ('H16', '4–5 PM',   '16:00', '17:00', 'B', 120),
  ('H17', '5–6 PM',   '17:00', '18:00', 'B', 130), ('H18', '6–7 PM',   '18:00', '19:00', 'B', 140),
  ('H19', '7–8 PM',   '19:00', '20:00', 'B', 150), ('H20', '8–9 PM',   '20:00', '21:00', 'B', 160),
  ('H21', '9–10 PM',  '21:00', '22:00', 'C', 170), ('H22', '10–11 PM', '22:00', '23:00', 'C', 180),
  ('H23', '11–12 PM', '23:00', '00:00', 'C', 190), ('H00', '12–1 AM',  '00:00', '01:00', 'C', 200),
  ('H01', '1–2 AM',   '01:00', '02:00', 'C', 210), ('H02', '2–3 AM',   '02:00', '03:00', 'C', 220),
  ('H03', '3–4 AM',   '03:00', '04:00', 'C', 230), ('H04', '4–5 AM',   '04:00', '05:00', 'C', 240),
  ('M0830', '8:30–9:30 AM',  '08:30', '09:30', 'MID', 300),
  ('M1230', '12:30–1:30 PM', '12:30', '13:30', 'MID', 310),
  ('M1730', '5:30–6:30 PM',  '17:30', '18:30', 'MID', 320),
  ('M0030', '12:30–1:30 AM', '00:30', '01:30', 'MID', 330),
  ('M0430', '4:30–5:30 AM',  '04:30', '05:30', 'MID', 340)
ON CONFLICT (slot_code) DO NOTHING;

-- ── working points ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_hourly_point (
    point_id              bigserial    PRIMARY KEY,
    label                 varchar(120) NOT NULL,
    location_id           integer      REFERENCES location (location_id),
    mrl                   varchar(40),
    material_category_id  integer      NOT NULL REFERENCES material_category (material_category_id),
    is_active             boolean      NOT NULL DEFAULT TRUE,
    sort_order            integer      NOT NULL DEFAULT 100,
    entry_id              varchar(50)  NOT NULL,
    entry_date            timestamptz  NOT NULL DEFAULT now(),
    updated_at            timestamptz  NOT NULL DEFAULT now(),
    updated_by            varchar(50),
    CONSTRAINT ck_mines_hourly_point_label CHECK (btrim(label) <> ''),
    CONSTRAINT ck_mines_hourly_point_mrl CHECK (mrl IS NULL OR btrim(mrl) <> '')
);
-- One spelling per point, whatever the case: "West Side OB" and "WEST SIDE OB"
-- would otherwise become two columns of the same place.
CREATE UNIQUE INDEX IF NOT EXISTS ux_mines_hourly_point_label
    ON mines_hourly_point (lower(btrim(label)));

-- ── trips ─────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_hourly_trip (
    report_date  date         NOT NULL,
    slot_code    varchar(10)  NOT NULL REFERENCES mines_hourly_slot (slot_code),
    point_id     bigint       NOT NULL REFERENCES mines_hourly_point (point_id),
    trips        smallint     NOT NULL,
    entry_id     varchar(50)  NOT NULL,
    entry_date   timestamptz  NOT NULL DEFAULT now(),
    updated_at   timestamptz  NOT NULL DEFAULT now(),
    updated_by   varchar(50),
    PRIMARY KEY (report_date, slot_code, point_id),
    CONSTRAINT ck_mines_hourly_trip_trips CHECK (trips >= 0 AND trips <= 999)
);
CREATE INDEX IF NOT EXISTS idx_mines_hourly_trip_point
    ON mines_hourly_trip (point_id, report_date);

-- ── remark and KAM per slot ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_hourly_note (
    report_date  date         NOT NULL,
    slot_code    varchar(10)  NOT NULL REFERENCES mines_hourly_slot (slot_code),
    remarks      text,
    kam          varchar(120),
    entry_id     varchar(50)  NOT NULL,
    entry_date   timestamptz  NOT NULL DEFAULT now(),
    updated_at   timestamptz  NOT NULL DEFAULT now(),
    updated_by   varchar(50),
    PRIMARY KEY (report_date, slot_code),
    CONSTRAINT ck_mines_hourly_note_any CHECK (remarks IS NOT NULL OR kam IS NOT NULL)
);

-- ── the log ───────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_hourly_log (
    log_id       bigserial    PRIMARY KEY,
    report_date  date,
    slot_code    varchar(10),
    point_id     bigint,
    field        varchar(10)  NOT NULL,
    action       varchar(10)  NOT NULL,
    old_value    text,
    new_value    text,
    entry_id     varchar(50)  NOT NULL,
    entry_date   timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT ck_mines_hourly_log_field  CHECK (field IN ('TRIPS', 'REMARKS', 'KAM', 'POINT')),
    CONSTRAINT ck_mines_hourly_log_action CHECK (action IN ('INSERT', 'UPDATE', 'DELETE'))
);
CREATE INDEX IF NOT EXISTS idx_mines_hourly_log_day
    ON mines_hourly_log (report_date, entry_date DESC);

-- ── the permission pair, the role, and its place in the entry chip ────────
-- As 137, 138 and 139 did for the other ten forms.
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES
  ('hourly.view', 'Operations', 'Read the hourly production report',
   'See a day''s trips by hour and working point, with the remarks and KAM '
   'against each hour.', FALSE, 514),
  ('hourly.edit', 'Operations', 'Enter the hourly production report',
   'Type a day''s trips by hour and working point, and add or retire working '
   'points.', FALSE, 515)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role (code, name, description, is_system, status, created_by)
VALUES ('ENTRY_HOURLY', 'Entry · Hourly Production',
        'File the hourly production report: trips by hour and working point, '
        'with the remark and KAM against each hour.',
        FALSE, 'ACTIVE', 'migration-146')
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-146'
  FROM role r, permission p
 WHERE r.code IN ('ENTRY_HOURLY', 'MANAGEMENT')
   AND p.code IN ('hourly.view', 'hourly.edit')
ON CONFLICT DO NOTHING;

UPDATE role SET group_code = 'DAILY_DATA_ENTRY'
 WHERE code = 'ENTRY_HOURLY'
   AND group_code IS DISTINCT FROM 'DAILY_DATA_ENTRY';
