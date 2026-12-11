-- 191: a title is a thing the company owns, not a typed string
--
-- Every post title has been free text. 132 distinct titles across 134 posts,
-- which is not a vocabulary — it is 132 separate acts of typing. "Dy Manager
-- AI ML" and "Deputy Manager AI/ML" would be two different jobs to this
-- database and the same job to everybody who works here, and nothing would
-- ever tell us which spelling won.
--
-- So titles become a list the company keeps: searchable when you fill a post,
-- addable when the job is genuinely new, and maintainable in one place
-- instead of 134.
--
-- The list is seeded from what is already in use rather than from an idea of
-- what the titles ought to be. Whatever HR has been calling these jobs IS the
-- vocabulary today; inventing a cleaner one here would just mean the real
-- titles come back as 132 new entries the first time somebody edits a post.
--
-- org_post keeps its title column. Thirty-odd queries select p.title and the
-- chart, the list, the presentation view and four endpoints all read it, so
-- replacing it with a join is a large change that buys nothing a cached
-- string does not. What it does buy is a way for the two to disagree — so
-- they are kept in step by triggers rather than by whoever edits next
-- remembering. Pick a title and the post takes that text; rename a title and
-- every post holding it follows, in the same statement.

SET lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS org_post_title (
    title_id    serial PRIMARY KEY,
    title       text NOT NULL,
    status      text NOT NULL DEFAULT 'ACTIVE',
    remarks     text,
    created_by  text NOT NULL DEFAULT 'migration-191',
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT org_post_title_not_blank CHECK (btrim(title) <> ''),
    CONSTRAINT org_post_title_status_known CHECK (status IN ('ACTIVE', 'RETIRED'))
);

COMMENT ON TABLE org_post_title IS
    'The titles the company uses for posts. Seeded from the titles already in '
    'use. A post points at one of these; its own title column carries the text '
    'and is kept in step by trigger, never by hand.';
COMMENT ON COLUMN org_post_title.status IS
    'RETIRED keeps a title out of the picker without touching the posts that '
    'already carry it — a job we no longer recruit for is still somebody''s job.';

-- Case and spacing are not a difference. Without this, "Safety Manager" and
-- "safety manager " are two entries and the picker shows both.
CREATE UNIQUE INDEX IF NOT EXISTS org_post_title_one_of_each
    ON org_post_title (lower(btrim(title)));

ALTER TABLE org_post ADD COLUMN IF NOT EXISTS title_id integer
    REFERENCES org_post_title(title_id);

COMMENT ON COLUMN org_post.title_id IS
    'Which entry in the title list this post uses. The title column holds the '
    'same text, kept in step by trigger. Null only for a post made before this '
    'migration that somehow escaped the backfill.';

CREATE INDEX IF NOT EXISTS org_post_by_title ON org_post (title_id)
    WHERE title_id IS NOT NULL;

-- Seed from what is actually in use, including inactive posts: a title on a
-- post somebody removed last week is still a title this company uses.
INSERT INTO org_post_title (title, remarks, created_by)
SELECT DISTINCT ON (lower(btrim(p.title)))
       btrim(p.title),
       'Seeded from the posts already using it.',
       'migration-191'
  FROM org_post p
 WHERE btrim(coalesce(p.title, '')) <> ''
 ORDER BY lower(btrim(p.title)), p.post_id
    ON CONFLICT DO NOTHING;

UPDATE org_post p
   SET title_id = t.title_id
  FROM org_post_title t
 WHERE lower(btrim(p.title)) = lower(btrim(t.title))
   AND p.title_id IS NULL;

-- A post takes its text from the list, so the two cannot drift.
CREATE OR REPLACE FUNCTION org_post_title_follows_the_list() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    IF NEW.title_id IS NOT NULL THEN
        SELECT t.title INTO NEW.title
          FROM org_post_title t WHERE t.title_id = NEW.title_id;
    END IF;
    RETURN NEW;
END;
$fn$;

DROP TRIGGER IF EXISTS org_post_title_in_step ON org_post;
CREATE TRIGGER org_post_title_in_step
    BEFORE INSERT OR UPDATE OF title_id, title ON org_post
    FOR EACH ROW EXECUTE FUNCTION org_post_title_follows_the_list();

-- Rename a title and every post holding it follows. This is the whole point
-- of the list: fixing a spelling in one place fixes it everywhere.
CREATE OR REPLACE FUNCTION org_post_titles_follow_a_rename() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    UPDATE org_post
       SET title = NEW.title, updated_at = now()
     WHERE title_id = NEW.title_id
       AND title IS DISTINCT FROM NEW.title;
    RETURN NEW;
END;
$fn$;

DROP TRIGGER IF EXISTS org_post_titles_follow ON org_post_title;
CREATE TRIGGER org_post_titles_follow
    AFTER UPDATE OF title ON org_post_title
    FOR EACH ROW WHEN (OLD.title IS DISTINCT FROM NEW.title)
    EXECUTE FUNCTION org_post_titles_follow_a_rename();

-- Guards. A seeded list that missed posts is worse than no list: the picker
-- would look complete and quietly omit real titles.
DO $guard$
DECLARE
    seeded  integer;
    orphans integer;
    adrift  integer;
BEGIN
    SELECT count(*) INTO seeded FROM org_post_title;
    IF seeded = 0 THEN
        RAISE EXCEPTION 'The title list is empty. Nothing was seeded.';
    END IF;

    SELECT count(*) INTO orphans FROM org_post
     WHERE btrim(coalesce(title, '')) <> '' AND title_id IS NULL;
    IF orphans > 0 THEN
        RAISE EXCEPTION '% posts carry a title that is not in the list.', orphans;
    END IF;

    SELECT count(*) INTO adrift
      FROM org_post p JOIN org_post_title t ON t.title_id = p.title_id
     WHERE p.title IS DISTINCT FROM t.title;
    IF adrift > 0 THEN
        RAISE EXCEPTION '% posts disagree with the list they point at.', adrift;
    END IF;

    RAISE NOTICE 'Title list: % entries, every post pointing at one.', seeded;
END;
$guard$;
