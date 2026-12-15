-- 197 · Daily Shift Report — every unit carries the name the old form gave it
-- ===========================================================================
--
-- OEE, the LCM, the tipper OEE and the Equipment dumper table now read the
-- shift log from the Daily Shift Report (backend/app/services/shift_log.py)
-- instead of MySQL balcorpdb.mines_tipper_details. They find a unit's rows by
-- the name the OLD form used -- dsr_unit.name_shift_log, or the OEE master's
-- through dsr_unit.oee_equip_id -- because that is the name the OEE roster,
-- the tipper settings and the dumper table are keyed on.
--
-- Seventeen units in use have no such name yet: they were added to the Daily
-- Shift Report under the mine's own labels ("TATA PRIMA-51", "Long Boom (Zaxis
-- 490)"). Without it PRIMA - 5135 .. 6035 vanish from the tipper OEE and the
-- dumper table, and TATA-490 and TATA-350(2) from the excavator OEE and the
-- LCM, for every day from 10 December 2026.
--
-- Each pairing below is the one minehub/backfill_dsr_from_tipper_details.py
-- copied the history under, and was checked by meter continuity: the old
-- form's closing meter on 9 December is the Daily Shift Report's opening
-- meter on 10 December.
--
-- Then every unit that has a shift-log name and no link yet is tied to the
-- OEE fleet master by that name -- the same rule the unit editor applies when
-- somebody types a shift-log name (daily_shift_report._link). A unit that is
-- already linked is not touched.
--
-- WHAT IS LEFT ALONE.
--   A unit that already has a shift-log name, whatever it is.
--   The two Atlas Copco drills: "DRILL-1" is already the shift-log name of
--   "Atlas Copco Drill ICM 260", and no screen that reads the shift log
--   lists drills.
--   The Daily Shift Report form: it shows the Equipment master's name, never
--   this one. Nothing it saves or shows changes.
--
-- Idempotent: every UPDATE only fills what is empty.
-- ===========================================================================
SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

UPDATE dsr_unit u
   SET name_shift_log = v.log_name, updated_at = now(), updated_by = 'migration-197'
  FROM (VALUES
        ('EQUIPMENT', 'Long Boom (Zaxis 490)',  'TATA-490'),
        ('EQUIPMENT', 'TATA HITACHI-350-2',     'TATA-350(2)'),
        ('EQUIPMENT', 'Dozco Dozer',            'DOZCO-D424C3'),
        ('EQUIPMENT', 'BD-80-15306',            'BD-80 DOZER'),
        ('EQUIPMENT', 'CAT DOZER D6R',          'CAT DOZER'),
        ('DUMPER',    'TATA PRIMA 0957',        'TATA HYVA(OD 02 DS 0957)'),
        ('DUMPER',    'TATA PRIMA 0904',        'TATA HYVA(OD 02 DS 0904)'),
        ('DUMPER',    'TATA PRIMA 0976',        'TATA HYVA(OD 02 DS 0976)'),
        ('DUMPER',    'OD 35 J 8973',           'TATA HYVA(OD 35 J 8973)'),
        ('DUMPER',    'OD 02 CZ 6336',          'TATA HYVA(OD 02 CZ 6336)'),
        ('DUMPER',    'TATA PRIMA-51',          'PRIMA-5135'),
        ('DUMPER',    'TATA PRIMA-52',          'PRIMA-5235'),
        ('DUMPER',    'TATA PRIMA-53',          'PRIMA-5335'),
        ('DUMPER',    'TATA PRIMA-54',          'PRIMA-5435'),
        ('DUMPER',    'TATA PRIMA-55',          'PRIMA-5535'),
        ('DUMPER',    'TATA PRIMA-56',          'PRIMA-5635'),
        ('DUMPER',    'TATA PRIMA-57',          'PRIMA-5735'),
        ('DUMPER',    'TATA PRIMA-58',          'PRIMA-5835'),
        ('DUMPER',    'TATA PRIMA-59',          'PRIMA-5935'),
        ('DUMPER',    'TATA PRIMA-60',          'PRIMA-6035')
       ) AS v(section, unit_name, log_name)
 WHERE u.section = v.section
   AND lower(btrim(u.name)) = lower(btrim(v.unit_name))
   AND u.name_shift_log IS NULL;

UPDATE dsr_unit u
   SET oee_equip_id = m.id
  FROM oee_equip_master m
 WHERE u.oee_equip_id IS NULL
   AND u.name_shift_log IS NOT NULL
   AND upper(btrim(m.name_shift_log)) = upper(btrim(u.name_shift_log))
   AND m.id = (SELECT min(m2.id) FROM oee_equip_master m2
                WHERE upper(btrim(m2.name_shift_log)) = upper(btrim(u.name_shift_log)));
