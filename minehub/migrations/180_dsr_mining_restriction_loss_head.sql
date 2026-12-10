-- 180 · Daily Shift Report — a MINING RESTRICTION loss head
-- ===========================================================================
--
-- The mine's sheet needs a loss-hours column for time lost to mining
-- restrictions, just before OTHER.
--
-- dsr_loss_column   one row: 'mines_restriction', the LCM's own key for the
--                   head (lcm_loss_head_setting, migration 104), so the
--                   column takes its controllability from the LCM like
--                   every other head. Sort order 225 puts it between
--                   IDLE DUE TO SAFETY POINT OF VIEW (220) and OTHER (230).
--
-- The form, its totals and the Excel download read the heads from this table,
-- so no application change goes with it. Nothing here touches any other
-- section's table.
--
-- Numbers 163-175 were already claimed in the live log when this was written;
-- 180 leaves room.
--
-- Safe to run twice. No BEGIN / COMMIT: it can be rehearsed in a transaction.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

INSERT INTO dsr_loss_column (column_code, label, sort_order, is_active)
VALUES ('mines_restriction', 'MINING RESTRICTION', 225, true)
ON CONFLICT (column_code) DO NOTHING;
