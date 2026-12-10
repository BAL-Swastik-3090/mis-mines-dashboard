-- 170: every vehicle answers the mine's own paper handover sheet -- tyre mounted or track chain mounted
--
-- WHERE THIS CAME FROM. The mine's "HANDOVER / TAKEOVER CHECK LIST" workbook
-- (December 2026) has two sheets, TYRE MOUNTED and CHAIN MOUNTED, 28 checks
-- each, answered Ok / Not Ok with a remark, then an overall condition of
-- Good / Needs Monitoring / Repair Required. The mine asked for it to apply to
-- every vehicle for now. Until today four machine types had a published
-- checklist and ten had a draft nobody had signed off.
--
-- ── WHAT THE PAPER HEADER BECOMES ──────────────────────────────────────────
-- Nothing new. A handover already records the date and shift, the machine
-- (type and number), the location, the HMR/KM reading, both operators with
-- their employee numbers, and a remark -- which is where "Any Observation"
-- goes. The signatures are the people named on the handover.
--
-- "Overall Equipment Condition" is the one line the session had nowhere to
-- put, and it is exactly the tri-state: OK = Good, CAUTION = Needs Monitoring,
-- NOT OK = Repair Required. So it is the last item, critical, because a
-- machine its operator calls "repair required" should not change hands.
--
-- ── WHAT IS A CHOICE, NOT THE PAPER ────────────────────────────────────────
-- The paper has no severities and no critical items, and a checklist with no
-- critical item cannot be published (services/hoto_admin.py). So, for now:
--   critical  brakes, steering, track chain, the trial run, and the overall
--             condition -- the things that mean the machine should not go;
--   HIGH      tyres, seat belt, reverse alarm, fire extinguisher, leakage,
--             boom, arm -- a fault restricts the machine;
--   LOW       AC, door, wipers, fuel level -- noted, not a work order;
--   MEDIUM    everything else.
-- The checks are grouped into sections in the paper's own order, and each
-- keeps its paper Sl.No. as its display order, so "item 11" is the brakes on
-- the tablet and on the clipboard alike. "Trail test run" is spelt "Trial".
--
-- ── WHICH MACHINES GET WHICH SHEET ─────────────────────────────────────────
-- By category, so a machine type added to the register later is covered:
--   CHAIN  DOZING, and any type whose code says EXCAVATOR;
--   TYRE   HAULAGE, GRADING, LIFTING, WATER, SUPPORT, LMV, and the rest of
--          EXCAVATION (wheel and backhoe loaders);
--   none   DRILLING keeps its own drill checklist -- the chain sheet asks
--          about a bucket and an arm a drill does not have -- and PUMP,
--          LIGHTING and OTHER are not vehicles.
--
-- ── NOTHING IS OVERWRITTEN ─────────────────────────────────────────────────
-- Each type gets a NEW version, ACTIVE from the day this runs. Earlier
-- versions stay ACTIVE on purpose: the resolver takes the latest
-- effective_from on or before the handover's own day, so a capture from last
-- week still resolves against what was in force last week (see publish() in
-- services/hoto_admin.py). The unsigned drafts are left as they are.
--
-- Safe to run twice: a type that already has a migration-170 template is
-- skipped, and sections and items are keyed on their order.
--
-- No BEGIN/COMMIT here, so it can be rehearsed inside a transaction and
-- rolled back.

SET lock_timeout = '5s';

CREATE TEMP TABLE m170_check (
    sheet     text,      -- TYRE | CHAIN
    sec_no    int,
    sec_name  text,
    item_no   int,       -- the paper's Sl.No.
    label     text,
    category  text,
    critical  boolean,
    severity  text,
    photo     boolean    -- photo required when NOT OK
) ON COMMIT DROP;

INSERT INTO m170_check VALUES
 -- ── TYRE MOUNTED ──
 ('TYRE', 1, 'General',                     1, 'Visual inspection',               'General',    false, 'MEDIUM',   true),
 ('TYRE', 2, 'Engine and fluids',           2, 'Engine condition',                'Engine',     false, 'MEDIUM',   true),
 ('TYRE', 2, 'Engine and fluids',           3, 'Engine oil level',                'Engine',     false, 'MEDIUM',   true),
 ('TYRE', 2, 'Engine and fluids',           4, 'Coolant level',                   'Engine',     false, 'MEDIUM',   true),
 ('TYRE', 2, 'Engine and fluids',           5, 'Hydraulic oil',                   'Hydraulics', false, 'MEDIUM',   true),
 ('TYRE', 2, 'Engine and fluids',           6, 'Transmission oil',                'Transmission', false, 'MEDIUM', true),
 ('TYRE', 2, 'Engine and fluids',           7, 'Fuel level',                      'Fuel',       false, 'LOW',      false),
 ('TYRE', 2, 'Engine and fluids',           8, 'Battery condition',               'Electrical', false, 'MEDIUM',   true),
 ('TYRE', 3, 'Tyres, brakes and steering',  9, 'Tyres condition',                 'Tyres',      false, 'HIGH',     true),
 ('TYRE', 3, 'Tyres, brakes and steering', 10, 'Tyre pressure',                   'Tyres',      false, 'MEDIUM',   true),
 ('TYRE', 3, 'Tyres, brakes and steering', 11, 'Brakes condition',                'Brakes',     true,  'CRITICAL', true),
 ('TYRE', 3, 'Tyres, brakes and steering', 12, 'Steering condition',              'Steering',   true,  'CRITICAL', true),
 ('TYRE', 4, 'Cab and signals',            13, 'Seat belt condition',             'Cab',        false, 'HIGH',     true),
 ('TYRE', 4, 'Cab and signals',            14, 'Lights condition',                'Electrical', false, 'MEDIUM',   true),
 ('TYRE', 4, 'Cab and signals',            15, 'Horn condition',                  'Electrical', false, 'MEDIUM',   true),
 ('TYRE', 4, 'Cab and signals',            16, 'AC condition',                    'Cab',        false, 'LOW',      true),
 ('TYRE', 4, 'Cab and signals',            17, 'Door condition',                  'Cab',        false, 'LOW',      true),
 ('TYRE', 4, 'Cab and signals',            18, 'Indicators condition',            'Electrical', false, 'MEDIUM',   true),
 ('TYRE', 4, 'Cab and signals',            19, 'Reverse alarm condition',         'Electrical', false, 'HIGH',     true),
 ('TYRE', 4, 'Cab and signals',            20, 'Wipers condition',                'Cab',        false, 'LOW',      true),
 ('TYRE', 4, 'Cab and signals',            21, 'Mirrors condition',               'Cab',        false, 'MEDIUM',   true),
 ('TYRE', 4, 'Cab and signals',            22, 'Windshield / Glass condition',    'Cab',        false, 'MEDIUM',   true),
 ('TYRE', 5, 'Safety equipment',           23, 'Safety guards',                   'Safety',     false, 'MEDIUM',   true),
 ('TYRE', 5, 'Safety equipment',           24, 'Fire extinguisher',               'Safety',     false, 'HIGH',     true),
 ('TYRE', 5, 'Safety equipment',           25, 'First aid kit',                   'Safety',     false, 'MEDIUM',   true),
 ('TYRE', 6, 'Trial run',                  26, 'Trial test run',                  'Trial run',  true,  'HIGH',     true),
 ('TYRE', 6, 'Trial run',                  27, 'Leakage (oil/fuel/hydraulic)',    'Trial run',  false, 'HIGH',     true),
 ('TYRE', 6, 'Trial run',                  28, 'Unusual noise/vibration',         'Trial run',  false, 'MEDIUM',   true),
 ('TYRE', 7, 'Overall',                    29, 'Overall equipment condition',     'Overall',    true,  'HIGH',     false),
 -- ── TRACK CHAIN MOUNTED ──
 ('CHAIN', 1, 'General',                    1, 'Visual inspection',               'General',    false, 'MEDIUM',   true),
 ('CHAIN', 2, 'Engine and fluids',          2, 'Engine condition',                'Engine',     false, 'MEDIUM',   true),
 ('CHAIN', 2, 'Engine and fluids',          3, 'Engine oil level',                'Engine',     false, 'MEDIUM',   true),
 ('CHAIN', 2, 'Engine and fluids',          4, 'Coolant level',                   'Engine',     false, 'MEDIUM',   true),
 ('CHAIN', 2, 'Engine and fluids',          5, 'Hydraulic oil',                   'Hydraulics', false, 'MEDIUM',   true),
 ('CHAIN', 2, 'Engine and fluids',          6, 'Transmission oil',                'Transmission', false, 'MEDIUM', true),
 ('CHAIN', 2, 'Engine and fluids',          7, 'Fuel level',                      'Fuel',       false, 'LOW',      false),
 ('CHAIN', 2, 'Engine and fluids',          8, 'Battery condition',               'Electrical', false, 'MEDIUM',   true),
 ('CHAIN', 3, 'Track and attachment',       9, 'Track chain condition',           'Track',      true,  'HIGH',     true),
 ('CHAIN', 3, 'Track and attachment',      10, 'Boom condition',                  'Attachment', false, 'HIGH',     true),
 ('CHAIN', 3, 'Track and attachment',      11, 'Arm condition',                   'Attachment', false, 'HIGH',     true),
 ('CHAIN', 3, 'Track and attachment',      12, 'Bucket condition',                'Attachment', false, 'MEDIUM',   true),
 ('CHAIN', 4, 'Cab and signals',           13, 'AC condition',                    'Cab',        false, 'LOW',      true),
 ('CHAIN', 4, 'Cab and signals',           14, 'Seat belt condition',             'Cab',        false, 'HIGH',     true),
 ('CHAIN', 4, 'Cab and signals',           15, 'Lights condition',                'Electrical', false, 'MEDIUM',   true),
 ('CHAIN', 4, 'Cab and signals',           16, 'Horn condition',                  'Electrical', false, 'MEDIUM',   true),
 ('CHAIN', 4, 'Cab and signals',           17, 'Door condition',                  'Cab',        false, 'LOW',      true),
 ('CHAIN', 4, 'Cab and signals',           18, 'Indicators condition',            'Electrical', false, 'MEDIUM',   true),
 ('CHAIN', 4, 'Cab and signals',           19, 'Reverse alarm condition',         'Electrical', false, 'HIGH',     true),
 ('CHAIN', 4, 'Cab and signals',           20, 'Wipers condition',                'Cab',        false, 'LOW',      true),
 ('CHAIN', 4, 'Cab and signals',           21, 'Mirrors condition',               'Cab',        false, 'MEDIUM',   true),
 ('CHAIN', 4, 'Cab and signals',           22, 'Windshield / Glass condition',    'Cab',        false, 'MEDIUM',   true),
 ('CHAIN', 5, 'Safety equipment',          23, 'Safety guards',                   'Safety',     false, 'MEDIUM',   true),
 ('CHAIN', 5, 'Safety equipment',          24, 'Fire extinguisher',               'Safety',     false, 'HIGH',     true),
 ('CHAIN', 5, 'Safety equipment',          25, 'First aid kit',                   'Safety',     false, 'MEDIUM',   true),
 ('CHAIN', 6, 'Trial run',                 26, 'Trial test run',                  'Trial run',  true,  'HIGH',     true),
 ('CHAIN', 6, 'Trial run',                 27, 'Leakage (oil/fuel/hydraulic)',    'Trial run',  false, 'HIGH',     true),
 ('CHAIN', 6, 'Trial run',                 28, 'Unusual noise/vibration',         'Trial run',  false, 'MEDIUM',   true),
 ('CHAIN', 7, 'Overall',                   29, 'Overall equipment condition',     'Overall',    true,  'HIGH',     false);

-- Which sheet each machine type answers. See the header for the rule.
CREATE TEMP TABLE m170_type ON COMMIT DROP AS
SELECT at.asset_type_id,
       CASE WHEN at.category = 'DOZING' OR at.code LIKE '%EXCAVATOR%' THEN 'CHAIN'
            ELSE 'TYRE' END AS sheet
  FROM asset_type at
 WHERE at.status = 'ACTIVE'
   AND at.category IN ('DOZING', 'EXCAVATION', 'HAULAGE', 'GRADING', 'LIFTING',
                       'WATER', 'SUPPORT', 'LMV');

-- ── the templates: a new version per type, in force from today ────────────
INSERT INTO hoto_checklist_template
       (asset_type_id, plant_id, org_unit_id, name, version, status,
        effective_from, notes, created_by)
SELECT m.asset_type_id, NULL, NULL,
       CASE m.sheet WHEN 'TYRE' THEN 'Tyre mounted handover'
                    ELSE 'Track chain mounted handover' END,
       COALESCE((SELECT max(t.version) FROM hoto_checklist_template t
                  WHERE t.asset_type_id = m.asset_type_id
                    AND t.plant_id IS NULL AND t.org_unit_id IS NULL), 0) + 1,
       'ACTIVE', CURRENT_DATE,
       'The mine''s paper HANDOVER / TAKEOVER CHECK LIST ('
         || CASE m.sheet WHEN 'TYRE' THEN 'TYRE MOUNTED' ELSE 'CHAIN MOUNTED' END
         || ' sheet), applied to every vehicle. Migration 170.',
       'migration-170'
  FROM m170_type m
 WHERE NOT EXISTS (SELECT 1 FROM hoto_checklist_template t
                    WHERE t.asset_type_id = m.asset_type_id
                      AND t.created_by = 'migration-170');

-- ── sections ───────────────────────────────────────────────────────────────
INSERT INTO hoto_checklist_section (template_id, name, display_order)
SELECT DISTINCT t.template_id, c.sec_name, c.sec_no
  FROM hoto_checklist_template t
  JOIN m170_type m  ON m.asset_type_id = t.asset_type_id
  JOIN m170_check c ON c.sheet = m.sheet
 WHERE t.created_by = 'migration-170'
ON CONFLICT DO NOTHING;

-- ── items ──────────────────────────────────────────────────────────────────
INSERT INTO hoto_checklist_item
       (section_id, label, response_type, category, is_critical,
        requires_photo_if_not_ok, default_severity, display_order, created_by)
SELECT s.section_id, c.label, 'OK_CAUTION_NOTOK', c.category, c.critical,
       c.photo, c.severity, c.item_no, 'migration-170'
  FROM hoto_checklist_template t
  JOIN m170_type m  ON m.asset_type_id = t.asset_type_id
  JOIN m170_check c ON c.sheet = m.sheet
  JOIN hoto_checklist_section s
       ON s.template_id = t.template_id AND s.display_order = c.sec_no
 WHERE t.created_by = 'migration-170'
ON CONFLICT DO NOTHING;
