-- 201_the_amira_chromium_loss_is_a_loss_head_like_any_other.sql
--
-- AMIRA's ROM Monetary Chromium Loss gets a CLASSIFICATION ROW, so that the
-- mine owns its loss type, its KAM and the node it rolls up to the same way
-- it owns every other loss head -- on the LCM KAM Selector, not in code.
--
-- WHY A ROW AND NOT A CONSTANT. The figure itself comes from AMIRA, but what
-- it IS -- controllable or not, whose it is, which card it lands on -- is the
-- mine's judgement and has already changed once. Hard-coding "Controllable,
-- Pramod Kumar, Head Mines Operation" would put three of the mine's decisions
-- in a Python file where nobody at the mine can see or alter them, which is
-- precisely what migration 101 moved the other 26 heads OUT of.
--
-- WHY IT DOES NOT BREAK THE MATRIX. Which loss heads EXIST is still read from
-- the columns of balcorpdb.mines_tipper_details; this table only ever answers
-- "how is this column classified". discover_loss_heads() walks the columns and
-- looks each one up here, so a row with no column behind it is simply never
-- consulted there -- the equipment-wise matrix cannot see it and cannot try to
-- SELECT it. get_loss_structure() asks for this one head BY NAME, which is the
-- only place the two meet.
--
-- EFFECTIVE FROM 1 NOVEMBER 2026, which is where minehub.mines_rom_entry
-- begins. AMIRA can produce a ROM figure for any period from that day on, and
-- a period whose head is unclassified would land the money in Unclassified at
-- the foot of the card instead of in Controllable. Dating it to today would
-- have made November behave differently from December for no reason anybody
-- could see on the screen.
--
-- sl_order 27 puts it after the 26 heads already numbered, so nothing above it
-- shifts.

SET lock_timeout = '5s';

SET LOCAL search_path TO minehub;

INSERT INTO lcm_loss_head_setting
       (column_name, effective_from, label, loss_type, kam_name,
        role_code, sl_order, is_active, entry_id)
VALUES ('chromium_loss_amira', DATE '2026-11-01', 'Chromium Loss (AMIRA)',
        'Controllable', 'Pramod Kumar', 'MINES_OPERATION', 27, true,
        'SEED-201')
ON CONFLICT DO NOTHING;
