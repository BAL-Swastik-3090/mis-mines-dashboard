-- 159: the notes that were already waiting.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- Migration 156 and the code that came with it put notes in the bell. They put
-- NEW notes in the bell. An alert is raised when somebody writes something,
-- and nothing raised one for anything written before the feature existed.
--
-- So the three requests that are the entire reason this was built are the
-- three the bell does not know about:
--
--   #3  WATER-TANKER-2    gravity sprinkling to be made pressurised
--   #4  TATA-HITACHI-210  excavator bucket to be converted to a bucket crusher
--   #5  EX-1              eddy pump attachment, to run a bottom pit for silt
--
-- All three written on 2 November 2026, all three still open, all three by the
-- same person, and none of them mentioning anybody — which is exactly why they
-- were never seen. Shipping a notification system that stays silent about them
-- would be a feature that works perfectly and changes nothing.
--
-- ── WHY THE TITLES CARRY NO NAME ────────────────────────────────────────────
-- Employee names live in MySQL, on the other side of the estate. SQL here
-- cannot reach them, and a title reading "3101 asked about EX-1" is worse than
-- one that does not try. What the reader of an old unanswered note actually
-- needs is not who wrote it but that it is still unanswered -- the name is one
-- click away in the thread, and the waiting is not.
--
-- ── WHY since_at IS THE NOTE'S OWN DATE ─────────────────────────────────────
-- opened_at is when the bell started carrying it, which is today. since_at is
-- when the thing began, which is 2 November. The bell measures from since_at,
-- so getting this wrong would announce three brand-new questions instead of
-- three that have been ignored for five weeks -- and the five weeks is the
-- whole point.

SET lock_timeout = '5s';

INSERT INTO platform_alert
       (alert_key, kind, title, detail, severity, audience,
        opened_at, since_at, last_seen_at)
SELECT 'note-' || n.comment_id,
       'Note',
       'A note on ' || n.thing || ' is waiting for an answer',
       CASE WHEN length(n.said) > 180
            THEN left(n.said, 179) || U&'\2026'
            ELSE n.said END,
       'WARN',
       --: Addressed to the people it named, or to nobody in particular, by
       --: the same rule a note written today follows. The writer is removed
       --: either way: nobody needs telling about their own question.
       CASE WHEN cardinality(n.mentions) > 0 THEN n.told END,
       now(), n.created_at, now()
  FROM (
    SELECT c.comment_id, c.created_at, c.mentions,
           array_remove(c.mentions, c.author_emp_id)          AS told,
           btrim(regexp_replace(c.body, '\s+', ' ', 'g'))     AS said,
           COALESCE(a.fleet_code, a.asset_ref, p.display_name,
                    lower(c.entity_type))                     AS thing
      FROM comment c
      LEFT JOIN asset a    ON c.entity_type = 'ASSET'
                          AND a.asset_id = c.entity_id
      LEFT JOIN operator o ON c.entity_type = 'OPERATOR'
                          AND o.operator_id = c.entity_id
      LEFT JOIN party p    ON p.party_id = o.party_id
     WHERE c.deleted_at IS NULL
       AND c.is_resolved = FALSE
       --: Top-level only. A reply is part of a question, not a second one,
       --: and three bells for one conversation is how a bell gets ignored.
       AND c.parent_id IS NULL
       --: Never twice, and never resurrecting one that has been closed. A
       --: migration that can be re-run is one a DBA can retry after a
       --: half-failed deploy without having to work out what it already did.
       AND NOT EXISTS (SELECT 1 FROM platform_alert x
                        WHERE x.alert_key = 'note-' || c.comment_id)
  ) n
 --: A note whose only mention is its own author is addressed to nobody at
 --: all, so it raises nothing rather than a notification with an empty
 --: audience that no query would ever match.
 WHERE cardinality(n.mentions) = 0 OR cardinality(n.told) > 0;
