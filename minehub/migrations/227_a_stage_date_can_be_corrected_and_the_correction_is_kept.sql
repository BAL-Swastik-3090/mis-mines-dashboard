-- 227: a stage's start date can be corrected, and every correction is kept
--
-- WHY. A stage change must begin on or after the day the current stage began,
-- and the refusal says "correct that stage first". There was no way to. Stages
-- recorded before the form asked "since when" (December 2026) are dated the day
-- somebody typed them, so the mine can know a machine was stripped on 16 Aug
-- and still be unable to say so: on 16 Dec 2026 the Atlas Copco drill read
-- "In workshop since 22 Sep" -- the day it was typed -- and the true
-- Cannibalised date was refused.
--
-- WHAT IS KEPT. The stage row itself is corrected, because every day-count and
-- availability figure reads it and must read the true date. The record of the
-- change is NOT lost: each correction is a row here -- the date before, the
-- date after, the stage before it that was re-closed and how, who, when, and
-- the sentence explaining why. The machine's Stage history shows them under
-- the stage they corrected.
--
-- Written by PUT /minehub/assets/{id}/lifecycle/{lifecycle_id}/started-on,
-- which needs platform.registry.approve.

SET lock_timeout = '5s';
SET search_path = minehub, public;

CREATE TABLE IF NOT EXISTS asset_lifecycle_correction (
    correction_id        bigserial   PRIMARY KEY,
    asset_lifecycle_id   bigint      NOT NULL
                         REFERENCES asset_lifecycle (asset_lifecycle_id) ON DELETE CASCADE,
    asset_id             bigint      NOT NULL,
    old_started_on       date        NOT NULL,
    new_started_on       date        NOT NULL,
    -- The stage before it, which ends the day before this one begins and so
    -- moves with it. NULL when the corrected stage was the machine's first.
    prev_lifecycle_id    bigint,
    prev_old_ended_on    date,
    prev_new_ended_on    date,
    reason               text        NOT NULL CHECK (btrim(reason) <> ''),
    corrected_by         text        NOT NULL,
    corrected_at         timestamptz NOT NULL DEFAULT now(),
    CHECK (new_started_on <> old_started_on)
);

CREATE INDEX IF NOT EXISTS asset_lifecycle_correction_lifecycle
    ON asset_lifecycle_correction (asset_lifecycle_id);
CREATE INDEX IF NOT EXISTS asset_lifecycle_correction_asset
    ON asset_lifecycle_correction (asset_id, corrected_at);

COMMENT ON TABLE asset_lifecycle_correction IS
    'Every correction to a stage''s start date: before, after, who, when, why. '
    'Migration 227.';

-- Read and appended to by the app; never updated or deleted by it.
GRANT SELECT, INSERT ON asset_lifecycle_correction TO mines_app;
GRANT USAGE ON SEQUENCE asset_lifecycle_correction_correction_id_seq TO mines_app;
