-- 145 · A ROM sample says where it went
-- ===========================================================================
--
-- A sample is filed on the ENTRY DAYWISE ROM screen the day it is dug, before
-- anyone knows what it assays. When the lab comes back low, that material is
-- not despatched as ore at all -- it goes to the COB plant. AMIRA's Ore chain
-- has no way to know that, so its ROM column counts tonnage that never
-- becomes ore, and the Block Model → ROM loss is measured over it too.
--
-- ── WHY NOT JUST DELETE THE ROW ─────────────────────────────────────────────
-- That is what the mine has been asking to do, and it is how this column came
-- to be written. Deleting is wrong in three separate ways:
--
--   * The mine DID dig it. Trips, face, shift and assay are all true, and the
--     day's excavation total is a production figure somebody reports.
--   * Geology's block model goes with it, and migration 133 gave that its own
--     permission precisely so one half could not destroy the other. The
--     ROM save endpoint already refuses that deletion by name.
--   * mines_rom_stack_line.rom_id is ON DELETE SET NULL (migration 135), so a
--     stack built out of the sample keeps the tonnage and silently loses its
--     parentage.
--
-- Correcting the accounting by falsifying production is not a trade this
-- platform makes. The destination is RECORDED, the same way migration 140
-- recorded a stack's material rather than banding it off its own assay.
--
-- ── WHY 'FINES' AND 'COB', AND WHY THE DEFAULT IS SAFE ──────────────────────
-- The mine's own two words (4 Dec 2026): a sample is FINES unless somebody
-- says otherwise, and COB is the diversion. This is NOT the HG/MG/LG/COB
-- vocabulary of mines_rom_stack.material_type and must not be confused with
-- it -- that one is a grade band plus a product and describes what a STACK is.
-- This one is a destination and describes where a PARCEL went. A FINES parcel
-- becomes an HG, MG or LG stack according to what it assays; the two axes
-- cross, they do not substitute.
--
-- A DEFAULT is used here where migration 140 deliberately refused one, and
-- the difference is worth stating because the next person will notice. 140
-- was labelling nine stacks whose material was a fact nobody had recorded, so
-- a blanket value would have been a guess about each. Here the blanket value
-- is correct by construction: before this column existed every ROM row was
-- counted as ore by AMIRA, so labelling all of them FINES reproduces every
-- figure the platform has ever published, to the kilogram. THIS MIGRATION
-- CHANGES NO PUBLISHED NUMBER. Only marking a row COB does that.
--
-- There is also nothing to derive from. A COB stack carries header figures
-- and is forbidden to have lines (140), so no historical COB parcel is linked
-- to the sample it came from. Which past rows went to the plant is not
-- recorded anywhere, and this migration does not pretend otherwise: history
-- stays as it reads today and only forward marking means anything.
--
-- ── THE LINE HALF ───────────────────────────────────────────────────────────
-- mines_rom_stack_line gets the same column, fetched from the sample when a
-- line is pulled in and overridable on the ROM STACK screen -- the same shape
-- the line's grade, FeO and moisture already have, audited by the same
-- `amended` flag.
--
-- Shifting material has no sample (135's chk_..._shifting_has_no_sample) and
-- so nothing to fetch; it takes the default, which is what it has always
-- effectively been.
--
-- ── THE RULE THAT CANNOT BE A CONSTRAINT ────────────────────────────────────
-- The mine confirmed (4 Dec 2026) that material marked COB NEVER goes onto an
-- ore stack. That makes "a COB sample with a line on a non-COB stack" an error
-- state rather than a case to reconcile -- but it spans three tables, so no
-- CHECK can express it. It is enforced in routers/rom_entry.py, which refuses
-- to mark a sample COB while it is stacked as ore and names the stack.
--
-- Said here so the next person looks there rather than concluding the
-- database forgot, exactly as 140 says of the COB-stack-has-no-lines rule.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── the sample's destination ───────────────────────────────────────────────
ALTER TABLE mines_rom_entry
  ADD COLUMN IF NOT EXISTS destination text NOT NULL DEFAULT 'FINES';

COMMENT ON COLUMN mines_rom_entry.destination IS
  'FINES / COB -- where the parcel went, recorded and never derived from '
  'assay. FINES is ore and is what AMIRA''s Ore chain counts; COB left for '
  'the beneficiation plant. NOT the HG/MG/LG/COB of mines_rom_stack.'
  'material_type, which bands a stack rather than routing a parcel.';

ALTER TABLE mines_rom_entry
  DROP CONSTRAINT IF EXISTS chk_mines_rom_entry_destination;
ALTER TABLE mines_rom_entry
  ADD CONSTRAINT chk_mines_rom_entry_destination
  CHECK (destination IN ('FINES', 'COB'));

-- AMIRA reads a period and splits it by stream, every time it is opened.
CREATE INDEX IF NOT EXISTS idx_mines_rom_entry_destination
    ON mines_rom_entry (on_date, destination);

-- ── the line's destination ─────────────────────────────────────────────────
ALTER TABLE mines_rom_stack_line
  ADD COLUMN IF NOT EXISTS destination text NOT NULL DEFAULT 'FINES';

COMMENT ON COLUMN mines_rom_stack_line.destination IS
  'FINES / COB, carried across from the sample when the line is fetched and '
  'overridable on the ROM STACK screen -- the same shape as the grade and '
  'moisture beside it. Shifting material has no sample and takes the default.';

ALTER TABLE mines_rom_stack_line
  DROP CONSTRAINT IF EXISTS chk_mines_rom_stack_line_destination;
ALTER TABLE mines_rom_stack_line
  ADD CONSTRAINT chk_mines_rom_stack_line_destination
  CHECK (destination IN ('FINES', 'COB'));

-- Written as an explicit backfill rather than left to the DEFAULT alone. It
-- is a no-op today -- every sample is FINES a moment after the ALTER above --
-- but it states the rule the line half obeys: a line's destination is its
-- sample's, and the fetch on the screen is only the live form of this.
UPDATE mines_rom_stack_line n
   SET destination = e.destination
  FROM mines_rom_entry e
 WHERE e.rom_id = n.rom_id
   AND n.destination <> e.destination;
