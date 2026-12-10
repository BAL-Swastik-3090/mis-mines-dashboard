-- 172: a photo keeps the hash it arrived with, as well as the hash of what is stored
--
-- ── WHY ────────────────────────────────────────────────────────────────────
-- From this release a photo is re-encoded when it arrives
-- (backend/app/services/hoto_photos.py). The file a tablet or phone sends can
-- carry the place it was taken and the phone's details in its EXIF, and a
-- file that only claims to be a JPEG can carry anything at all. Decoding the
-- picture and writing it again keeps the picture and nothing else.
--
-- That breaks the one link the tablet and the office shared. The tablet
-- hashes the file it took and keeps that hash on its own record for good; the
-- office no longer holds that file, only a picture made from it.
--
-- So there are two hashes, and each is true of something:
--
--   sha256           the bytes in `content`, as it always was. Anybody can
--                    check a stored photo against it.
--   received_sha256  the bytes that arrived, checked against the tablet's own
--                    hash BEFORE they were re-encoded. It is what ties the
--                    stored picture back to the file on the tablet.
--
-- Rows from before this were stored as sent, so their sha256 already is the
-- hash they arrived with. received_sha256 stays NULL on them rather than
-- being back-filled with a claim nobody checked at the time; the duplicate
-- check in hoto_photos.py compares against both columns for that reason.
--
-- ── SAFE TO RUN ON A LIVE TABLE ──────────────────────────────────────────────
-- Nullable with no default, so adding it is a change to the catalogue, not a
-- rewrite of the table. lock_timeout so that, if somebody is holding the
-- table, this fails in five seconds instead of queueing every reader behind
-- it. No BEGIN/COMMIT here, so it can be rehearsed inside a transaction.
--
-- ── ORDER ───────────────────────────────────────────────────────────────────
-- Apply BEFORE the backend that writes the column is deployed. Until it is,
-- every photo upload fails with a 500, which the tablet retries on each sync,
-- so nothing is lost -- but nothing arrives either.

SET lock_timeout = '5s';

ALTER TABLE hoto_photo ADD COLUMN IF NOT EXISTS received_sha256 char(64);

COMMENT ON COLUMN hoto_photo.received_sha256 IS
  'sha256 of the bytes as they arrived, checked against the sending device''s own hash '
  'before the photo was re-encoded. sha256 is of the stored content. NULL on photos '
  'stored before migration 172, which were stored as sent.';
