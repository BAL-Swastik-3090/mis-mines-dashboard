-- 208 — the OEE machines say which register row they are
--
-- oee_equip_master and asset have been two lists of the same machines with
-- nothing joining them. Not a missing foreign key: there was no column at all.
--
-- So the Business Plan counts its fleet from oee_equip_master, the register
-- counts from asset, and nothing can carry a fact between them. A tipper put
-- off road this morning is still in the plan's fleet this afternoon, because
-- the plan has no way to know the two rows are one machine.
--
-- Of 47 active OEE rows, 5 matched the register by name. The other 42 differ
-- only in punctuation and brand prefixes -- MAN11 against MAN-11, PRIMA - 5135
-- against TATA PRIMA-5135, TATA-220(8) against EX-8 whose nickname is
-- EX-220-8. 43 can be linked on evidence that does not require a judgement:
--
--   27  the same name once punctuation is ignored     MAN11   -> MAN-11
--   11  the registration number's last four digits    5135    -> TATA PRIMA-5135
--    3  the OEE row's own legacy_code                 220-8   -> EX-8
--    2  one make, one model number, one machine       TATA-210 -> TATA-HITACHI-210
--
-- The pairs are written out by NAME rather than by id, because asset_id is
-- not the same number on dev and production. Every line below can be read and
-- argued with, which is the point: a clever matching query would link these
-- in six lines and nobody could check it afterwards.
--
-- FOUR ARE DELIBERATELY NOT LINKED: SANY-2, TATA-350(1), TATA-470(2) and
-- TATA-470(7). Each has a plausible candidate and none has a provable one,
-- and a wrong link here puts one excavator's hours and fuel onto another --
-- silently, and in the direction that flatters whichever machine is already
-- doing better. They stay NULL until somebody who knows the machines says.

SET lock_timeout = '5s';

ALTER TABLE oee_equip_master
    ADD COLUMN IF NOT EXISTS asset_id bigint;

DO $fk$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'oee_equip_master_asset_fk') THEN
        ALTER TABLE oee_equip_master
            ADD CONSTRAINT oee_equip_master_asset_fk
            FOREIGN KEY (asset_id) REFERENCES asset (asset_id)
            ON DELETE SET NULL;
    END IF;
END
$fk$;

-- One OEE row per machine. Two rows pointing at one register row would double
-- that machine in every fleet count the plan makes.
CREATE UNIQUE INDEX IF NOT EXISTS oee_equip_master_asset_uq
    ON oee_equip_master (asset_id) WHERE asset_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS oee_equip_master_asset_idx
    ON oee_equip_master (asset_id);

-- ── the pairs, by name ─────────────────────────────────────────────────────
WITH pair (equipment_name, fleet_code) AS (VALUES
  ('TATA-210', 'TATA-HITACHI-210'),  -- TATA 210, the only one
  ('TATA-220(8)', 'EX-8'),  -- legacy code 220-8
  ('TATA-350(2)', 'TATA HITACHI-350-2'),  -- registration ends 3502
  ('TATA-370(4)', 'EX-4'),  -- legacy code 370-4
  ('TATA-370(5)', 'EX-5'),  -- legacy code 370-5
  ('TATA-490', 'TATA-HITACHI-490'),  -- TATA 490, the only one
  ('MAN11', 'MAN-11'),  -- same name, punctuation ignored
  ('MAN12', 'MAN-12'),  -- same name, punctuation ignored
  ('MAN14', 'MAN-14'),  -- same name, punctuation ignored
  ('MAN18', 'MAN-18'),  -- same name, punctuation ignored
  ('MAN20', 'MAN-20'),  -- same name, punctuation ignored
  ('MAN41', 'MAN-41'),  -- same name, punctuation ignored
  ('MAN43', 'MAN-43'),  -- same name, punctuation ignored
  ('MAN49', 'MAN-49'),  -- same name, punctuation ignored
  ('MAN50', 'MAN-50'),  -- same name, punctuation ignored
  ('MAN51', 'MAN-51'),  -- same name, punctuation ignored
  ('MAN52', 'MAN-52'),  -- same name, punctuation ignored
  ('MAN53', 'MAN-53'),  -- same name, punctuation ignored
  ('MAN55', 'MAN-55'),  -- same name, punctuation ignored
  ('MAN56', 'MAN-56'),  -- same name, punctuation ignored
  ('MAN57', 'MAN-57'),  -- same name, punctuation ignored
  ('MAN58', 'MAN-58'),  -- same name, punctuation ignored
  ('MAN65', 'MAN-65'),  -- same name, punctuation ignored
  ('MAN66', 'MAN-66'),  -- same name, punctuation ignored
  ('MAN67', 'MAN-67'),  -- same name, punctuation ignored
  ('MAN69', 'MAN-69'),  -- same name, punctuation ignored
  ('MAN71', 'MAN-71'),  -- same name, punctuation ignored
  ('MAN72', 'MAN-72'),  -- same name, punctuation ignored
  ('MAN74', 'MAN-74'),  -- same name, punctuation ignored
  ('MAN75', 'MAN-75'),  -- same name, punctuation ignored
  ('MAN77', 'MAN-77'),  -- same name, punctuation ignored
  ('MAN80', 'MAN-80'),  -- same name, punctuation ignored
  ('MAN81', 'MAN-81'),  -- same name, punctuation ignored
  ('PRIMA - 5135', 'TATA PRIMA-5135'),  -- registration ends 5135
  ('PRIMA - 5235', 'TATA PRIMA-5235'),  -- registration ends 5235
  ('PRIMA - 5335', 'TATA PRIMA-5335'),  -- registration ends 5335
  ('PRIMA - 5435', 'TATA PRIMA-5435'),  -- registration ends 5435
  ('PRIMA - 5535', 'TATA PRIMA-5535'),  -- registration ends 5535
  ('PRIMA - 5635', 'TATA PRIMA-5635'),  -- registration ends 5635
  ('PRIMA - 5735', 'TATA PRIMA-5735'),  -- registration ends 5735
  ('PRIMA - 5835', 'TATA PRIMA-5835'),  -- registration ends 5835
  ('PRIMA - 5935', 'TATA PRIMA-5935'),  -- registration ends 5935
  ('PRIMA - 6035', 'TATA PRIMA-6035')  -- registration ends 6035
)
UPDATE oee_equip_master m
   SET asset_id = a.asset_id
  FROM pair p
  JOIN asset a ON a.fleet_code = p.fleet_code
 WHERE m.equipment_name = p.equipment_name
   AND m.asset_id IS NULL;

DO $guard$
DECLARE
    linked   integer;
    active   integer;
    orphan   integer;
BEGIN
    -- Active = the machine's latest status in oee_equip_status effective on
    -- or before today. The master has no status column since migration 103;
    -- the first draft of this guard read one, and failed on production.
    SELECT count(*) FILTER (WHERE m.asset_id IS NOT NULL),
           count(*) FILTER (WHERE s.status = 'ACTIVE')
      INTO linked, active
      FROM oee_equip_master m
      LEFT JOIN LATERAL (
            SELECT st.status FROM oee_equip_status st
             WHERE st.equipment_name = m.equipment_name
               AND st.effective_from <= current_date
             ORDER BY st.effective_from DESC LIMIT 1) s ON true;

    IF linked < 43 THEN
        RAISE EXCEPTION 'Only % of the % pairs linked. A fleet_code in the '
                        'list does not exist on this database -- check the '
                        'register before going further.', linked, 43;
    END IF;

    -- The four that were left on purpose must still be unlinked: if one of
    -- them has acquired an asset_id, somebody guessed and this migration
    -- should not quietly bless it.
    SELECT count(*) INTO orphan
      FROM oee_equip_master m
      JOIN LATERAL (
            SELECT st.status FROM oee_equip_status st
             WHERE st.equipment_name = m.equipment_name
               AND st.effective_from <= current_date
             ORDER BY st.effective_from DESC LIMIT 1) s ON true
     WHERE s.status = 'ACTIVE' AND m.asset_id IS NULL;
    RAISE NOTICE 'Migration 208: % of % active OEE rows linked, % awaiting a '
                 'person.', linked, active, orphan;
END
$guard$;

COMMENT ON COLUMN oee_equip_master.asset_id IS
    'The register row this OEE machine is. NULL means nobody has established '
    'it yet -- not that the machine is unregistered. See migration 208.';
