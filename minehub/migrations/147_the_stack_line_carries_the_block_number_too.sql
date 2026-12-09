-- 147 · The stack line carries the block number too
-- ===========================================================================
--
-- Migration 146 gave the ROM sample its block number: the bench and three
-- grid parts, assembled as mRL-x-y-z and never stored. The stack line already
-- copies the bench and the model's grade off the sample it was built from --
-- block_mrl and block_cr2o3_pct, fetched on pick and overridable here, with
-- the `amended` flag saying when the two have been made to differ.
--
-- Everything 146 says about the three parts applies here unchanged: text and
-- not numeric because the number is an identifier, all three or none, never
-- without a bench, and the number assembled on reading rather than stored.
--
-- ── WHY THE LINE GETS ITS OWN COPY AND NOT A JOIN ───────────────────────────
-- The same reason block_mrl is a column here and not a lookup through
-- rom_id. mines_rom_stack_line.rom_id is ON DELETE SET NULL (migration 135),
-- so a sample that is later corrected away leaves its line standing with the
-- tonnage intact and no parentage -- and the block the material came out of
-- is still a fact about that line. A joined block number would blank itself
-- at exactly the moment the record became the only copy.
--
-- It is also overridable for the same reason the bench is: the person
-- building the stack is looking at the parcel, and migration 135 decided that
-- what they see on the heap outranks what was typed days earlier. `amended`
-- already records that they changed it.
--
-- ── SHIFTING MATERIAL ───────────────────────────────────────────────────────
-- Shifting lines have no sample at all (chk_..._shifting_has_no_sample), so
-- there is nothing to fetch and nothing to assemble. They keep NULLs here,
-- exactly as they already do for the bench and the grade.
--
-- ── THE BACKFILL IS A NO-OP TODAY, AND IS WRITTEN DOWN ANYWAY ───────────────
-- Every one of the 66 samples has NULL parts this morning -- 146 went in
-- today and nobody has typed a block number yet -- so the UPDATE below moves
-- nothing. It is here to state the rule the line half obeys: a line's block
-- number is its sample's, and the fetch on the ROM STACK screen is only the
-- live form of this. Same shape as migration 145's line backfill.
--
-- THIS MIGRATION CHANGES NO PUBLISHED FIGURE. Nothing reads these columns but
-- the screen that shows them.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

ALTER TABLE mines_rom_stack_line
  ADD COLUMN IF NOT EXISTS block_x varchar(20),
  ADD COLUMN IF NOT EXISTS block_y varchar(20),
  ADD COLUMN IF NOT EXISTS block_z varchar(20);

COMMENT ON COLUMN mines_rom_stack_line.block_x IS
  'Block grid part x, carried across from the sample when the line is fetched '
  'and overridable on the ROM STACK screen -- the same shape as the bench and '
  'the grade beside it. The block number is block_mrl-block_x-block_y-block_z, '
  'assembled on reading and never stored. See migration 146.';
COMMENT ON COLUMN mines_rom_stack_line.block_y IS 'Block grid part y. See block_x.';
COMMENT ON COLUMN mines_rom_stack_line.block_z IS 'Block grid part z. See block_x.';

ALTER TABLE mines_rom_stack_line
  DROP CONSTRAINT IF EXISTS chk_mines_rom_stack_line_block_parts_not_blank;
ALTER TABLE mines_rom_stack_line
  ADD CONSTRAINT chk_mines_rom_stack_line_block_parts_not_blank
  CHECK (
      (block_x IS NULL OR btrim(block_x) <> '')
  AND (block_y IS NULL OR btrim(block_y) <> '')
  AND (block_z IS NULL OR btrim(block_z) <> '')
  );

ALTER TABLE mines_rom_stack_line
  DROP CONSTRAINT IF EXISTS chk_mines_rom_stack_line_block_number_complete;
ALTER TABLE mines_rom_stack_line
  ADD CONSTRAINT chk_mines_rom_stack_line_block_number_complete
  CHECK (
      (block_x IS NULL AND block_y IS NULL AND block_z IS NULL)
   OR (block_x IS NOT NULL AND block_y IS NOT NULL AND block_z IS NOT NULL
       AND block_mrl IS NOT NULL)
  );

-- Guarded on the line's own bench, not the sample's. The CHECK above wants a
-- bench on THIS row, and a line that never took one is not given one here --
-- restating a bench is a different change from carrying the parts across.
UPDATE mines_rom_stack_line n
   SET block_x = e.block_x, block_y = e.block_y, block_z = e.block_z
  FROM mines_rom_entry e
 WHERE e.rom_id = n.rom_id
   AND e.block_x IS NOT NULL
   AND n.block_mrl IS NOT NULL
   AND n.block_x IS NULL;
