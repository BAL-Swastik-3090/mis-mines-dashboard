-- 190 · Daily Shift Report — an HSD FILLING loss head
-- ===========================================================================
--
-- The mine's sheet needs a loss-hours column for time lost to HSD filling,
-- just before MINING RESTRICTION.
--
-- dsr_loss_column   one row: 'hsd_filling', the LCM's own key for the head
--                   (lcm_loss_head_setting, "H.S.D filling", Non
--                   Controllable), so the column takes its controllability
--                   from the LCM like every other head. Sort order 223 puts
--                   it between IDLE DUE TO SAFETY POINT OF VIEW (220) and
--                   MINING RESTRICTION (225, migration 180).
--
-- The form, its totals and the Excel download read the heads from this table,
-- so no application change goes with it. Nothing here touches any other
-- section's table.
--
-- 185 was already claimed in the live log when this was written; 190 leaves
-- room above it.
--
-- Safe to run twice. No BEGIN / COMMIT: it can be rehearsed in a transaction.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

INSERT INTO dsr_loss_column (column_code, label, sort_order, is_active)
VALUES ('hsd_filling', 'HSD FILLING', 223, true)
ON CONFLICT (column_code) DO NOTHING;
