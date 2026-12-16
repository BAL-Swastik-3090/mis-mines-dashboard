-- 210: the seven OEE machines migration 208 could not name, named by the mine
--
-- Migration 208 linked 43 of the OEE machines to their register rows by
-- matching names, registration tails and legacy codes. Seven it would not
-- guess at, because a wrong link is worse than no link: an OEE figure would
-- then be attributed to the wrong machine and nothing would look broken.
--
-- The mine has now given the mapping for those seven. The same list also
-- named six machines 208 had already linked, and it agreed with every one of
-- them -- 6 of 6, no disagreement -- which is the only evidence we have that
-- 208's matching was sound, so it is worth writing down here.
--
-- Nothing is overwritten. Each statement touches a row only while its
-- asset_id IS NULL, so an already-linked machine keeps the link it has and a
-- re-run changes nothing.

SET lock_timeout = '5s';

UPDATE oee_equip_master m
   SET asset_id = a.asset_id
  FROM asset a, (VALUES
        ('TATA-470(7)', 'EX-7'),                  -- Long Boom 7 (Zaxis 470)
        ('TATA-470(2)', 'EX-2'),                  -- Long Boom 2 (Zaxis 470 GI)
        ('TATA-350(1)', 'TATA-HITACHI-350'),      -- Tata Hitachi-350
        ('SANY-2',      'SANY-480'),              -- Sany-480
        ('EV 1',        'EV-LIUGONG-922-FE-1'),   -- EV EX-1
        ('EV 2',        'EV-LIUGONG-922-FE-2'),   -- EV EX-2
        ('TATA-370(6)', 'EX-6')                   -- EX-370-6 (EXCAVATOR)
       ) AS pair (equipment_name, fleet_code)
 WHERE m.equipment_name = pair.equipment_name
   AND a.fleet_code     = pair.fleet_code
   AND m.asset_id IS NULL;

DO $$
DECLARE
    linked   int;
    claimed  int;
BEGIN
    SELECT count(*) INTO linked
      FROM oee_equip_master m
      JOIN asset a ON a.asset_id = m.asset_id
     WHERE (m.equipment_name, a.fleet_code) IN (
            ('TATA-470(7)', 'EX-7'), ('TATA-470(2)', 'EX-2'),
            ('TATA-350(1)', 'TATA-HITACHI-350'), ('SANY-2', 'SANY-480'),
            ('EV 1', 'EV-LIUGONG-922-FE-1'), ('EV 2', 'EV-LIUGONG-922-FE-2'),
            ('TATA-370(6)', 'EX-6'));
    IF linked <> 7 THEN
        RAISE EXCEPTION 'expected all seven named machines linked, found %', linked;
    END IF;

    -- The unique index allows one OEE row per register row. If a machine were
    -- claimed twice its production would be counted twice, and a double count
    -- reads as a good day rather than as an error.
    SELECT count(*) INTO claimed FROM (
        SELECT asset_id FROM oee_equip_master
         WHERE asset_id IS NOT NULL
         GROUP BY asset_id HAVING count(*) > 1) d;
    IF claimed > 0 THEN
        RAISE EXCEPTION 'a register row is claimed by more than one OEE machine (% of them)', claimed;
    END IF;

    RAISE NOTICE 'migration 210: seven machines linked; no register row claimed twice';
END $$;
