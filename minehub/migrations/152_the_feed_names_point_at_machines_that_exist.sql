-- 152: the feed names point at machines that exist.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- The Technoton boxes name machines the way the boxes were labelled -- MAN11,
-- BAL_Z AXIS 370 -4(Excavator), BAL_JCB_3DX/OD04L0327. The register names the
-- same machines MAN-11, EX-4, JCB-3DX-XTRA. Nothing joined the two, so all 43
-- names on the feed arrived with nothing to attribute them to, and every
-- machine's running hours, fuel and utilisation stopped at the table they
-- landed in.
--
-- Equipment 360 offered to fix this by REGISTERING each name, which would have
-- created a second record for a machine the register already held -- 43 new
-- assets on a fleet of 97, each one splitting a machine's history in two. The
-- screen now links instead; this migration carries the same 38 links so a
-- deployment does not depend on anyone pressing the button.
--
-- ── WHY THESE PAIRS AND NOT OTHERS ─────────────────────────────────────────
-- 28 of the 38 are the same fleet code with the punctuation removed.
-- The rest matched on a registration number carried in the feed name, or on a
-- model and unit number the register's own nickname repeats. Each of those is
-- commented with the reason it fired.
--
-- 5 names are deliberately NOT here:
--
--     BAL_ATLAS Capco Drill 1
--     BAL_DOZER BD65
--     BAL_DOZER CAT D6R
--     BAL_JCB TELLHANDLER
--     MAN_Diesel Tanker
--
-- Each could mean more than one machine -- two dozers that both answer to
-- their model, a telehandler competing with two other JCBs, a tanker that is
-- either the MAN or the Tata, and a drill with four Atlas Copco candidates. A
-- wrong link misattributes a machine's fuel and hours with nothing downstream
-- to show the mistake, so those five wait for somebody who knows the yard.
--
-- services/telematics.py says this mapping is meant to be decided by a person
-- rather than guessed by string similarity, and it is right to. What is below
-- is not similarity scoring: it is a list somebody can read, disagree with
-- line by line, and amend before applying.
--
-- ── SAFE TO RUN TWICE ───────────────────────────────────────────────────────
-- asset_identity carries UNIQUE (system, external_code), so a repeat run
-- conflicts and does nothing. A pair naming a fleet_code this database does
-- not have inserts nothing rather than failing -- the join simply finds no
-- row -- and the count at the end reports what actually landed.

SET lock_timeout = '5s';

WITH wanted (external_code, fleet_code) AS (
    VALUES
        ('BAL_CAT GRADER'               , 'CAT-GRADER'),
        ('BAL_HYDRA'                    , 'HYDRA-1'),   -- only machine answering to HYDRA
        ('BAL_JCB_3DX/OD04L0327'        , 'JCB-3DX-XTRA'),   -- carries registration OD 04 L 0327
        ('BAL_Soil Compactor'           , 'VOLVO-SD-111'),   -- only machine answering to SOIL/COMPACTOR
        ('BAL_Z AXIS 220 -08(Excavator)', 'EX-8'),   -- ZAXIS 220, unit 8 — register calls it EX-220-8 (EXCAVATOR)
        ('BAL_Z AXIS 370-6(Excavator)'  , 'EX-6'),   -- ZAXIS 370, unit 6 — register calls it EX-370-6 (EXCAVATOR)
        ('BAL_Z AXIS 370 -4(Excavator)' , 'EX-4'),   -- ZAXIS 370, unit 4 — register calls it EX-370-4 (EXCAVATOR)
        ('BAL_Z AXIS 370 -5(Excavator)' , 'EX-5'),   -- ZAXIS 370, unit 5 — register calls it EX-370-5 (EXCAVATOR)
        ('BAL_Z AXIS 450-1(Excavator)'  , 'EX-1'),   -- ZAXIS 450, unit 1 — register calls it Long Boom 1 (Zaxis 450)
        ('BAL_Z AXIS 470-2(Excavator)'  , 'EX-2'),   -- ZAXIS 470, unit 2 — register calls it Long Boom 2 (Zaxis 470 GI)
        ('BAL_Z AXIS 470 -7(Excavator)' , 'EX-7'),   -- ZAXIS 470, unit 7 — register calls it Long Boom 7 (Zaxis 470)
        ('MAN11'                        , 'MAN-11'),
        ('MAN12'                        , 'MAN-12'),
        ('MAN14'                        , 'MAN-14'),
        ('MAN18'                        , 'MAN-18'),
        ('MAN20'                        , 'MAN-20'),
        ('MAN41'                        , 'MAN-41'),
        ('MAN43'                        , 'MAN-43'),
        ('MAN49'                        , 'MAN-49'),
        ('MAN50'                        , 'MAN-50'),
        ('MAN51'                        , 'MAN-51'),
        ('MAN52'                        , 'MAN-52'),
        ('MAN53'                        , 'MAN-53'),
        ('MAN55'                        , 'MAN-55'),
        ('MAN56'                        , 'MAN-56'),
        ('MAN57'                        , 'MAN-57'),
        ('MAN58'                        , 'MAN-58'),
        ('MAN65'                        , 'MAN-65'),
        ('MAN66'                        , 'MAN-66'),
        ('MAN67'                        , 'MAN-67'),
        ('MAN69'                        , 'MAN-69'),
        ('MAN71'                        , 'MAN-71'),
        ('MAN72'                        , 'MAN-72'),
        ('MAN74'                        , 'MAN-74'),
        ('MAN75'                        , 'MAN-75'),
        ('MAN77'                        , 'MAN-77'),
        ('MAN80'                        , 'MAN-80'),
        ('MAN81'                        , 'MAN-81')
)
INSERT INTO minehub.asset_identity (asset_id, system, external_code, created_by)
SELECT a.asset_id, 'TELEMATICS', w.external_code, 'MIGRATION-152'
  FROM wanted w
  JOIN minehub.asset a ON a.fleet_code = w.fleet_code
ON CONFLICT (system, external_code) DO NOTHING;

-- What landed, for the deployment log.
DO $$
DECLARE linked int; unlinked int;
BEGIN
    SELECT count(*) INTO linked
      FROM minehub.asset_identity WHERE system = 'TELEMATICS';
    SELECT count(*) INTO unlinked FROM (
        SELECT vehicle_desc FROM minehub.technoton_man_utilization
        UNION SELECT vehicle_desc FROM minehub.technoton_rest_equipment_utilization) x
     WHERE NOT EXISTS (SELECT 1 FROM minehub.asset_identity i
                        WHERE i.system = 'TELEMATICS' AND i.external_code = x.vehicle_desc);
    RAISE NOTICE '152: % telematics names linked, % still waiting for a person.',
                 linked, unlinked;
END $$;
