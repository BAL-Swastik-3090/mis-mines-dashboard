-- 189: a person can answer to two people, for different things
--
-- Every chart so far has had one line per post, which forces a lie in both
-- directions. A safety officer in a department answers to the department head
-- for his day and to the mine's safety head for how safety is done. Draw only
-- the first and safety has no organisation; draw only the second and his
-- actual boss is missing.
--
-- So org_post gains a second line. The existing reports_to_post_id stays what
-- it has always been — the departmental line, the solid one, who runs your
-- day. functional_reports_to_post_id is the functional line, the dotted one,
-- who sets how you do the work.
--
-- One each, which is why these are columns and not a table. A post with two
-- functional bosses is a post nobody can describe, and every time an
-- organisation has tried it the second one turns out to be an interest, not
-- a reporting line. If that is ever wrong the column becomes a table and the
-- data moves; starting with the table would be building for a case nobody has
-- yet asked for.
--
-- The chart walks the solid line only. A dotted line is drawn where both ends
-- are on screen, and never recursed into: it is not a containment, and a tree
-- that follows both lines is not a tree.

SET lock_timeout = '5s';

ALTER TABLE org_post ADD COLUMN IF NOT EXISTS functional_reports_to_post_id bigint;

ALTER TABLE org_post DROP CONSTRAINT IF EXISTS org_post_functional_reports_to_fkey;
ALTER TABLE org_post ADD CONSTRAINT org_post_functional_reports_to_fkey
    FOREIGN KEY (functional_reports_to_post_id) REFERENCES org_post (post_id);

-- Answering to yourself is not a reporting line.
ALTER TABLE org_post DROP CONSTRAINT IF EXISTS org_post_functional_not_self;
ALTER TABLE org_post ADD CONSTRAINT org_post_functional_not_self
    CHECK (functional_reports_to_post_id IS NULL
           OR functional_reports_to_post_id <> post_id);

-- And a dotted line that lands on the same person as the solid one says
-- nothing. It is almost always somebody filling the field in because it was
-- empty, and it would draw as a second line to a box already connected.
ALTER TABLE org_post DROP CONSTRAINT IF EXISTS org_post_functional_adds_something;
ALTER TABLE org_post ADD CONSTRAINT org_post_functional_adds_something
    CHECK (functional_reports_to_post_id IS NULL
           OR reports_to_post_id IS NULL
           OR functional_reports_to_post_id <> reports_to_post_id);

CREATE INDEX IF NOT EXISTS org_post_by_functional_line
    ON org_post (functional_reports_to_post_id)
 WHERE functional_reports_to_post_id IS NOT NULL;

COMMENT ON COLUMN org_post.reports_to_post_id IS
    'The departmental line: who runs this person''s day. Solid on the chart, '
    'and the only line the tree is built from.';
COMMENT ON COLUMN org_post.functional_reports_to_post_id IS
    'The functional line: who sets how the work is done, when that is somebody '
    'other than the departmental manager. Dotted on the chart, drawn only when '
    'both ends are on screen, never recursed into.';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'minehub' AND table_name = 'org_post'
                      AND column_name = 'functional_reports_to_post_id') THEN
        RAISE EXCEPTION 'the functional line column is not there';
    END IF;
END $$;
