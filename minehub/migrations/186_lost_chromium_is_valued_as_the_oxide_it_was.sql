-- 186_lost_chromium_is_valued_as_the_oxide_it_was.sql
--
-- WHAT LOST CHROMIUM IS WORTH STOPS BEING A FERRO-CHROME CALCULATION.
--
-- Until now AMIRA valued a chromium loss through the metal it would have
-- become: divide by the FeCr grade to get tonnes of ferro-chrome not made,
-- multiply by (NSR - variable cost) to get the contribution forgone. Three
-- terms, all of them smelter economics, and all of them assuming the furnace
-- was waiting on that ore.
--
-- The mine values it as ORE instead. Chromium is sold and assayed as the
-- oxide, so the loss is converted back to Cr2O3 by the same stoichiometry
-- that made it chromium in the first place, and priced per tonne of oxide:
--
--     Cr2O3 lost (t)  = Cr lost (t) x 152/104      (= / 0.6842, x 1.4615)
--     Value lost (Rs) = Cr2O3 lost (t) x cr2o3_value_per_t
--
-- ONE NEW TERM, NOT THREE. 152/104 is stoichiometry and stays a constant in
-- services/amira.py -- it is the inverse of the CR2O3_TO_CR already there,
-- and a form offering to change it would move every Net Chromium figure on
-- the screen with nothing to show it had been touched. The price is the only
-- thing that is policy, so the price is the only thing this column holds.
--
-- WHY IT JOINS THIS TABLE RATHER THAN GETTING ONE OF ITS OWN. It is the same
-- question the table already answers -- "what is a tonne of lost chromium
-- worth in the month this report ends in" -- and the same effective-dated
-- answer. A second table would need its own period lookup, its own cache and
-- its own staleness rule, and the two could disagree about which month a
-- report belongs to with nothing on the screen to show it.
--
-- THE THREE FeCr COLUMNS ARE NOT DROPPED. They are what every figure before
-- this migration was computed from, and a report re-run over October has to
-- be able to say what it used. They stop being read by AMIRA, not by history.
--
-- BACKFILL, AND THE ASSUMPTION IN IT. Both existing periods -- April 2026 and
-- November 2026 -- are seeded at 20,000, the figure the mine gave. April's
-- own oxide price was never stated and may not have been 20,000; its NSR
-- certainly was not November's. Seeding it keeps April's report priced rather
-- than blank, but it is an ASSUMPTION, written down here because it is
-- invisible on the screen. File April's real figure through the rate entry
-- tab if it differed, and this row is corrected in place.

SET lock_timeout = '5s';

SET LOCAL search_path TO minehub;

ALTER TABLE mines_fecr_contribution_rate
    ADD COLUMN IF NOT EXISTS cr2o3_value_per_t numeric(12,2);

-- Seeded, then made mandatory. Done in this order so the column can be NOT
-- NULL without a DEFAULT: a default would quietly price a period nobody
-- stated a price for, which is the failure this table exists to prevent.
UPDATE mines_fecr_contribution_rate
   SET cr2o3_value_per_t = 20000.00
 WHERE cr2o3_value_per_t IS NULL;

ALTER TABLE mines_fecr_contribution_rate
    ALTER COLUMN cr2o3_value_per_t SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'chk_fecr_rate_cr2o3_value_positive') THEN
        ALTER TABLE mines_fecr_contribution_rate
            ADD CONSTRAINT chk_fecr_rate_cr2o3_value_positive
                CHECK (cr2o3_value_per_t > 0);
    END IF;
END $$;

COMMENT ON COLUMN mines_fecr_contribution_rate.cr2o3_value_per_t IS
    'Rs per tonne of Cr2O3. AMIRA values a chromium loss as the oxide it was: '
    'Cr lost x 152/104 x this. Replaces the FeCr route from migration 143; '
    'those three columns are kept so older reports can say what they used.';
