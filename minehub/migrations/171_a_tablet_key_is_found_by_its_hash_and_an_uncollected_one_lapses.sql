-- 171: a tablet's key is found by its hash, and an approval nobody collects really does lapse
--
-- From the pre-VAPT review of the HOTO tablet server (10 December 2026),
-- items 4 and 5. Goes with the changes to services/hoto_devices.py in the
-- same commit.
--
-- ── WHY AN INDEX ON token_hash ─────────────────────────────────────────────
-- Every request a tablet makes is authenticated, and authenticate() used to
-- read every device row that had a token and compare each in turn. That is a
-- full read of the table per call, from the internet, growing with the fleet.
-- It now looks the presented key up by its SHA-256, which needs this index to
-- be one row rather than a scan.
--
-- UNIQUE because two devices sharing a key hash would mean one key opening
-- two devices, which nothing should ever produce: keys are 256 random bits.
-- Partial, because a device that has no key yet (waiting, turned down,
-- retired) has NULL here, and there are many of those.
--
-- ── WHAT "EXPIRES REGARDLESS" NOW MEANS ────────────────────────────────────
-- Migration 119 said an approved credential waiting in `pending_token`
-- "expires regardless, at pending_token_expires_at". It did not. The expiry
-- only stopped claim() handing it over; the credential stayed in the row in
-- the clear for good, and its hash went on being accepted.
--
-- The code now erases both once the 48-hour window has closed, and puts the
-- device back to waiting, so the office must approve it again (with the
-- pairing code). That happens the next time anything looks at the queue.
-- This file does the same once, now, to any approval already sitting past its
-- window, so no plain credential outlives the deployment waiting for a
-- device or an approver to call in. The UPDATE is the same as the one in
-- expire_stale(); keep them alike.
--
-- Collected keys are NOT given a maximum age here. Tablets running app 0.3.0
-- have no way to fetch a new key, so expiring theirs would lock them all out
-- at once. That needs an app release with rotation first.
--
-- ── A REQUEST NOBODY ANSWERS ───────────────────────────────────────────────
-- No schema change. After 7 days a waiting request is closed as REJECTED,
-- which the status check from 119 already allows, with approved_by and
-- approved_at left NULL. A person's refusal always fills both (reject(), and
-- hoto_device_approval_is_attributed keeps them together), so the NULLs are
-- what tells "it lapsed" apart from "somebody said no". Written on the column
-- below so the next reader does not have to find this file.
--
-- Safe to run twice: the index is IF NOT EXISTS, and the UPDATE only touches
-- rows still holding an expired credential.
--
-- No BEGIN/COMMIT here, so it can be rehearsed inside a transaction and
-- rolled back.

SET lock_timeout = '5s';

CREATE UNIQUE INDEX IF NOT EXISTS hoto_device_token_hash_key
    ON hoto_device (token_hash)
 WHERE token_hash IS NOT NULL;

-- Approvals already past their pickup window: both copies of the key go, and
-- an ACTIVE device goes back to waiting. Every right-hand side reads the row
-- as it was, so the remark still names the approver being cleared.
UPDATE hoto_device
   SET pending_token = NULL, pending_token_expires_at = NULL,
       token_hash = NULL, token_issued_at = NULL,
       status = CASE WHEN status = 'ACTIVE' THEN 'PENDING' ELSE status END,
       requested_at = CASE WHEN status = 'ACTIVE' THEN now() ELSE requested_at END,
       approved_by = NULL, approved_at = NULL,
       remarks = COALESCE(remarks || ' | ', '') || 'allowed by '
                 || COALESCE(approved_by, 'the office')
                 || ' but not collected within 48 hours, '
                 || 'so the credential was erased on '
                 || to_char(now(), 'DD Mon YYYY HH24:MI')
                 || CASE WHEN status = 'ACTIVE'
                         THEN '; waiting to be allowed again' ELSE '' END
 WHERE pending_token IS NOT NULL
   AND (pending_token_expires_at IS NULL OR pending_token_expires_at <= now());

COMMENT ON COLUMN hoto_device.token_hash IS
    'SHA-256 of the device key; the key itself is never stored once collected. '
    'Looked up directly (unique partial index, migration 171), then compared in '
    'constant time. A row that still holds pending_token is refused even when '
    'this matches.';

COMMENT ON COLUMN hoto_device.pending_token IS
    'A credential in the clear, between approval and the device collecting it. '
    'NULLed on collection. Once pending_token_expires_at passes it is erased '
    'together with token_hash and the device goes back to PENDING, so the office '
    'must approve again (migration 171; migration 119 promised this but nothing '
    'did it). Collecting it requires the install''s own claim secret. Nothing '
    'else in this schema stores a plain credential.';

COMMENT ON COLUMN hoto_device.approved_at IS
    'When a person decided: approved, or turned down (REJECTED). Always set '
    'with approved_by. A REJECTED row with both NULL is a request that lapsed '
    'after 7 days unanswered, not a refusal, and the device may ask again '
    '(migration 171).';
