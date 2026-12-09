-- 146 · A block model row carries its block number
-- ===========================================================================
--
-- Geology does not work in benches alone. A parcel comes off a BLOCK, and the
-- mine names that block the way its model does: the bench level, then the
-- three grid parts, joined by dashes.
--
--     mRL 80,      x 2,    y 3,  z 5.4    ->  80-2-3-5.4
--     mRL 85-95,   x 3.5,  y 7,  z 5.4    ->  85-95-3.5-7-5.4
--
-- Until now the ROM sample recorded the bench and the grade the model gives
-- it, and nothing said WHICH block of that bench. Two parcels off the same
-- mRL with different expected grades were indistinguishable on the sheet.
--
-- ── WHY THE BLOCK NUMBER ITSELF IS NOT A COLUMN ─────────────────────────────
-- It is the mRL and these three parts joined by dashes, and nothing else. The
-- mRL is already stored, free text since migration 136, and Geology corrects
-- a bench spelling after the fact -- that is the whole reason the form offers
-- the spellings already used. A stored block number would keep the old
-- spelling while the mRL beside it changed, and the sheet would then hold two
-- answers to one question.
--
-- So the number is assembled where it is shown, from these columns, exactly
-- as migration 140 refused to store the ratio next to the figures it divides.
-- Three parts and a bench are the fact; the number is how it reads.
--
-- ── WHY TEXT AND NOT numeric ────────────────────────────────────────────────
-- Because a block number is an IDENTIFIER, and an identifier's spelling IS
-- the identifier. numeric reads 5.40 back as 5.4 and 05 back as 5, which
-- quietly renames the block between the save and the next person's search.
-- The mine asked for a column that takes "any type of number"; text takes
-- every one of them and hands back what was typed.
--
-- This is the lesson migration 136 already paid for on the mRL beside it: a
-- box that will not take what the survey wrote is a box people type around.
-- Nothing here refuses a decimal, a leading zero or a minus sign -- a grid
-- coordinate may legitimately be negative, and a block number is not the
-- platform's to spell.
--
-- Whitespace is removed entirely rather than collapsed, which is the one way
-- this differs from the mRL's handling: a bench may be written 'RL 80 ~ 82'
-- and the space is part of it, whereas a coordinate has no internal space
-- that means anything, and '5 . 4' and '5.4' are one block.
--
-- ── ALL THREE, OR NONE, AND NEVER WITHOUT A BENCH ───────────────────────────
-- A block number missing a part is not a shorter block number, it is not a
-- block number: '80--3-5.4' names nothing, and neither does '2-3-5.4' with no
-- bench in front of it. The CHECK below makes the three travel together and
-- requires the mRL they hang off.
--
-- NULLABLE, because 64 of the 66 samples already carry a block model filed
-- before this column existed and there is nothing anywhere to derive their
-- grid parts from. An old row keeps its bench and its grade and shows no
-- block number, which is the truth about it. THIS MIGRATION CHANGES NO
-- PUBLISHED FIGURE: nothing reads these columns but the sheet that displays
-- them, and AMIRA's block model term is block_cr2o3_pct, untouched.
--
-- The ROM STACK line is deliberately left alone. It copies the bench and the
-- grade off the sample for a reader's convenience; the block number is
-- Geology's identifier for the parcel, and a stack is an assembly of parcels
-- from more than one. Add it there only if the mine asks for it by name.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

ALTER TABLE mines_rom_entry
  ADD COLUMN IF NOT EXISTS block_x varchar(20),
  ADD COLUMN IF NOT EXISTS block_y varchar(20),
  ADD COLUMN IF NOT EXISTS block_z varchar(20);

COMMENT ON COLUMN mines_rom_entry.block_x IS
  'Block grid part x. Text, stored exactly as Geology typed it, because the '
  'block number it builds is an identifier: block_mrl-block_x-block_y-block_z, '
  'assembled on reading and never stored.';
COMMENT ON COLUMN mines_rom_entry.block_y IS 'Block grid part y. See block_x.';
COMMENT ON COLUMN mines_rom_entry.block_z IS 'Block grid part z. See block_x.';

-- Nothing but spaces is not a coordinate. Caught here as well as in the
-- router because a blank part would build a block number with a hole in it.
ALTER TABLE mines_rom_entry
  DROP CONSTRAINT IF EXISTS chk_mines_rom_entry_block_parts_not_blank;
ALTER TABLE mines_rom_entry
  ADD CONSTRAINT chk_mines_rom_entry_block_parts_not_blank
  CHECK (
      (block_x IS NULL OR btrim(block_x) <> '')
  AND (block_y IS NULL OR btrim(block_y) <> '')
  AND (block_z IS NULL OR btrim(block_z) <> '')
  );

ALTER TABLE mines_rom_entry
  DROP CONSTRAINT IF EXISTS chk_mines_rom_entry_block_number_complete;
ALTER TABLE mines_rom_entry
  ADD CONSTRAINT chk_mines_rom_entry_block_number_complete
  CHECK (
      (block_x IS NULL AND block_y IS NULL AND block_z IS NULL)
   OR (block_x IS NOT NULL AND block_y IS NOT NULL AND block_z IS NOT NULL
       AND block_mrl IS NOT NULL)
  );
