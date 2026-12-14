-- 192: a body is not a vacant seat
--
-- The Board drew as "Vacant", because the chart knows one kind of post —
-- a seat, with one person in it — and an empty seat is a vacancy. A board is
-- not a seat. Nobody is being recruited to be the board, no date is running
-- against it, and a chart that puts it in the same red dashed box as a real
-- unfilled post makes the real ones easier to ignore.
--
-- So org_post gains is_body: this post is held collectively, so empty is its
-- normal state and not a gap. It keeps the Board out of the vacancy count,
-- out of the "no head at all" tile, and out of the red box.
--
-- The Board's members are deliberately not recorded. Who sits on it is not
-- the mine's to maintain, and a half-filled list of directors would be worse
-- than none: somebody would read the gaps as facts.

SET lock_timeout = '5s';

ALTER TABLE org_post ADD COLUMN IF NOT EXISTS is_body boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN org_post.is_body IS
    'True when the post is a body held collectively — a board, a committee — '
    'rather than a seat for one person. An empty body is its normal state, '
    'not a vacancy, so it is excluded from vacancy counts and gap lists.';

-- Board of Directors, which is what it is called.
UPDATE org_unit
   SET name = 'Board of Directors',
       purpose = 'The board of Balasore Alloys. Drawn so the chart has one top '
                 'that is the company rather than the mine. Its members are not '
                 'recorded here: who sits on the board is not the mine''s to '
                 'maintain, and a partial list would read as a complete one.',
       updated_at = now()
 WHERE code = 'BOARD' AND name <> 'Board of Directors';

UPDATE org_post p
   SET title = 'Board of Directors',
       is_body = true,
       remarks = 'A body, not a seat. Held collectively, so it is never vacant '
                 'and never counted as a gap.',
       updated_at = now()
  FROM org_unit u
 WHERE u.org_unit_id = p.org_unit_id AND u.code = 'BOARD'
   AND (p.title <> 'Board of Directors' OR NOT p.is_body);

-- Rename it through the title list, because writing org_post.title directly
-- does not stick once 191 has run.
--
-- 191 puts a BEFORE trigger on org_post that takes the title from the list
-- whenever title or title_id is written. In filename order 191 runs first, so
-- the UPDATE above is reverted to whatever the list says — which is 'Board',
-- the name 188 gave it — and the guard below then reports the board is not
-- marked as a body. It is; only the rename was lost. This never showed on dev
-- because here the file ran as 190, before the trigger existed, and it was
-- caught on production where the numbering had been corrected.
--
-- Fighting the trigger would be the wrong fix. Renaming through the list is
-- the behaviour 191 was built for, and it leaves the two columns agreeing
-- rather than papering over a disagreement.
DO $board$
DECLARE
    tid integer;
BEGIN
    -- 191 may not have run: this file was applied before it on both databases
    -- that already exist, and must stay correct in that order too.
    IF to_regclass('org_post_title') IS NULL THEN
        RETURN;
    END IF;

    INSERT INTO org_post_title (title, remarks, created_by)
    VALUES ('Board of Directors',
            'The board. A body rather than a seat.', 'migration-192')
       ON CONFLICT DO NOTHING;

    SELECT t.title_id INTO tid FROM org_post_title t
     WHERE lower(btrim(t.title)) = 'board of directors';

    -- Writing title_id is what makes the trigger set the text, so this is the
    -- rename rather than a second record of it.
    UPDATE org_post p
       SET title_id = tid, updated_at = now()
      FROM org_unit u
     WHERE u.org_unit_id = p.org_unit_id AND u.code = 'BOARD'
       AND p.title_id IS DISTINCT FROM tid;
END;
$board$;

-- A body cannot carry an open vacancy: nothing is being filled.
DELETE FROM org_post_vacancy v
 USING org_post p
 WHERE v.post_id = p.post_id AND p.is_body
   AND v.status NOT IN ('FILLED', 'DROPPED');

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
                    WHERE u.code = 'BOARD' AND p.is_body
                      AND p.title = 'Board of Directors') THEN
        RAISE EXCEPTION 'the board post is not marked as a body';
    END IF;

    IF EXISTS (SELECT 1 FROM org_post_vacancy v JOIN org_post p ON p.post_id = v.post_id
                WHERE p.is_body AND v.status NOT IN ('FILLED', 'DROPPED')) THEN
        RAISE EXCEPTION 'a body still carries an open vacancy';
    END IF;
END $$;
