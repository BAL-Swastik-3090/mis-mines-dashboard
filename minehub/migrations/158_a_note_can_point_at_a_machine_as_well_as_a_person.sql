-- 158: a note can point at a machine as well as a person.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- A note already reaches a person: type @ and the mention lands in
-- comment.mentions, and from migration 156 it reaches their bell. It has no
-- way to point at a machine. So "the bucket from MAN-66 went onto EX-1" is a
-- sentence about two machines that is attached to neither of them in any way
-- a query can follow, and the second machine finds out nothing.
--
-- ── WHY THE IDS ARE STORED AND NOT JUST THE TEXT ───────────────────────────
-- The body keeps what the writer typed -- "/EX-1" -- because that is what
-- makes the sentence readable a year later and in an export. But EX-1 is a
-- fleet code, and fleet codes are corrected: the register has renamed
-- machines before and will again. An id resolved at the moment of writing
-- survives that; text does not.
--
-- It also makes the link answerable in the other direction. "What has anybody
-- said about this machine" currently means notes written ON it. With this it
-- also means notes that mention it, which is where the interesting ones are:
-- nobody opens MAN-66 to write that its bucket went elsewhere.
--
-- ── WHY A TOKEN RATHER THAN A FREE SLASH ───────────────────────────────────
-- A slash followed by a word is extremely common in ordinary text -- 08/12/2026,
-- and/or, 3/4 shift. So a token only becomes a link when the code resolves to
-- a machine the register actually holds AND its id was stored here. A date can
-- never accidentally become a link to a machine, because no machine is called
-- 2026.

SET lock_timeout = '5s';

ALTER TABLE comment
    ADD COLUMN IF NOT EXISTS asset_mentions bigint[] NOT NULL DEFAULT '{}';

COMMENT ON COLUMN comment.asset_mentions IS
    'Machines this note points at, resolved when it was written. The body '
    'keeps the code the writer typed; this keeps what it meant. Not a '
    'foreign key array -- the same reason entity_id is not one. '
    'Migration 158.';

-- "Where has this machine been mentioned", which is the point of storing it.
CREATE INDEX IF NOT EXISTS comment_asset_mentions
    ON comment USING gin (asset_mentions)
    WHERE deleted_at IS NULL;

-- ── ownership ───────────────────────────────────────────────────────────────
DO $$
DECLARE established_owner text;
BEGIN
    SELECT pg_get_userbyid(c.relowner) INTO established_owner
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'minehub' AND c.relname = 'asset';

    IF established_owner IS NOT NULL THEN
        EXECUTE format('ALTER TABLE minehub.comment OWNER TO %I', established_owner);
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON minehub.comment TO mines_app';
    END IF;
END $$;
