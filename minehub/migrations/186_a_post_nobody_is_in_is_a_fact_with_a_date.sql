-- A post nobody is in is a fact with a date.
--
-- `org_post` already says a post exists and `org_post_holding` already says
-- who is in it, so a post with no open holding is already, technically,
-- vacant. What nothing records is the part anybody acts on: since WHEN, WHY,
-- how many, and what is being done about it.
--
-- "Vacant" is a state people walk past. "Vacant 94 days" is an argument. The
-- whole value of this table is the date in it.
--
-- WHY A TABLE AND NOT COLUMNS ON org_post. A post is long-lived; a vacancy is
-- an episode in its life, and a post can have several over the years. Columns
-- on the post would hold only the current one and would quietly overwrite the
-- last — losing exactly the history that answers "how long does this role
-- normally take to fill", which is the question a sanctioned-strength
-- argument turns on.
--
-- CLOSED, NEVER DELETED, for the same reason. A vacancy that was filled or
-- dropped is evidence. Deleting it leaves a register that can only describe
-- today.
--
-- WHAT THIS MIGRATION ALSO LOADS, and the honesty owed about it:
--
--   * The seven posts that are empty in the register RIGHT NOW. These are
--     facts already in the database, not readings of anything.
--
--   * The sixteen vacancies named in the structure deck of 08-12-2026. Their
--     placement under a department is MY READING of that deck, not something
--     the deck states in a field, so every one is written with
--     `needs_confirming = true` and is marked in the UI until somebody who
--     knows says otherwise. A guess presented as a fact is the thing this
--     whole register is supposed to stop.
--
--   * `vacant_since` for the deck's sixteen is the DECK'S OWN DATE, because
--     the deck does not say when any post fell empty. That is an assumption
--     and is flagged as one (`since_is_assumed`). An invented date would make
--     the ageing column — the only number here that does any work — a
--     fiction, and a confident one.
--
-- ONE DISAGREEMENT IS DELIBERATELY LEFT STANDING. The deck draws "Head Mining
-- Operation" as unfilled. The register has post #31 Head of Mining Operation
-- with a holder in it. Both are recorded, neither is overwritten, and the
-- disagreement is surfaced rather than resolved by whichever source ran last.
-- One of them is out of date and only a person knows which.

SET lock_timeout = '5s';

-- ---------------------------------------------------------------- the table
CREATE TABLE IF NOT EXISTS org_post_vacancy (
    vacancy_id        bigserial PRIMARY KEY,
    post_id           bigint      NOT NULL REFERENCES org_post (post_id),

    status            text        NOT NULL DEFAULT 'OPEN',
    reason            text        NOT NULL DEFAULT 'SANCTIONED_NOT_FILLED',
    priority          text        NOT NULL DEFAULT 'NORMAL',

    -- The number that makes the list uncomfortable to read, which is its job.
    vacant_since      date        NOT NULL,
    -- True when vacant_since is a stand-in rather than the real date. Kept
    -- because an assumed date and a known one must never look alike in a
    -- column people are about to make a hiring case from.
    since_is_assumed  boolean     NOT NULL DEFAULT false,
    target_fill_date  date,

    -- How many people this vacancy is for. The deck needs it already:
    -- "Vacant 1 - Executive Timekeeper" is a count.
    headcount         integer     NOT NULL DEFAULT 1,

    -- Why the post exists. Six months on, nobody remembers why "Process
    -- Control Manager" was opened, and the vacancy nobody can justify is the
    -- one that gets cut - sometimes rightly, sometimes not.
    purpose           text,
    notes             text,

    -- Where this row came from, and whether a human has agreed it. The same
    -- proposed-then-confirmed idea org_post_holding already uses, for the
    -- same reason: a reading of a document is not a fact until somebody says
    -- it is.
    source            text        NOT NULL DEFAULT 'MANUAL',
    needs_confirming  boolean     NOT NULL DEFAULT false,
    confirmed_by      text,
    confirmed_at      timestamptz,

    closed_on         date,
    closed_note       text,

    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    created_by        text,

    CONSTRAINT org_post_vacancy_status_known CHECK (status IN (
        'PROPOSED', 'OPEN', 'IN_RECRUITMENT', 'OFFER_MADE',
        'ON_HOLD', 'FILLED', 'DROPPED')),
    CONSTRAINT org_post_vacancy_reason_known CHECK (reason IN (
        'NEW_POST', 'RESIGNATION', 'RETIREMENT', 'TRANSFER',
        'DEATH_IN_SERVICE', 'SANCTIONED_NOT_FILLED', 'UNKNOWN')),
    CONSTRAINT org_post_vacancy_priority_known CHECK (priority IN (
        'CRITICAL', 'HIGH', 'NORMAL', 'LOW')),
    CONSTRAINT org_post_vacancy_source_known CHECK (source IN (
        'MANUAL', 'DECK_2026_12_08', 'DERIVED_EMPTY_POST')),
    CONSTRAINT org_post_vacancy_headcount_sane CHECK (headcount BETWEEN 1 AND 500),
    -- A closed vacancy carries the date it closed, and an open one does not.
    CONSTRAINT org_post_vacancy_closed_has_date CHECK (
        (status IN ('FILLED', 'DROPPED')) = (closed_on IS NOT NULL))
);

-- One OPEN vacancy per post. A post can have many over the years, but only
-- one of them can be the live one, and two would double-count every headcount
-- figure drawn from this table.
CREATE UNIQUE INDEX IF NOT EXISTS org_post_vacancy_one_live_per_post
    ON org_post_vacancy (post_id)
 WHERE status NOT IN ('FILLED', 'DROPPED');

CREATE INDEX IF NOT EXISTS org_post_vacancy_by_age
    ON org_post_vacancy (vacant_since)
 WHERE status NOT IN ('FILLED', 'DROPPED');

COMMENT ON TABLE org_post_vacancy IS
    'An unfilled post, with the date it fell empty and what is being done '
    'about it. Closed rather than deleted - how long a post stood open is '
    'the evidence next year''s manpower case is made from.';

-- -------------------------------------------------- the one missing unit
-- Nine of the deck''s ten departments already have a unit. Underground Mines
-- does not, so its head has nowhere to hang.
INSERT INTO org_unit (code, name, parent_id, status, unit_type, created_by)
SELECT 'UNDERGROUND', 'Underground Mines',
       (SELECT org_unit_id FROM org_unit WHERE code = 'SUKINDA_MINES'),
       'ACTIVE', 'DEPARTMENT', 'migration-186'
 WHERE NOT EXISTS (SELECT 1 FROM org_unit WHERE code = 'UNDERGROUND');

-- --------------------------------------------- the deck''s vacant posts
-- Placement under a department is a reading of the deck, which is why every
-- row below is written needs_confirming. Codes are matched rather than ids
-- hard-coded, so this behaves the same on a database where the ids differ.
WITH wanted (unit_code, title, post_type, headcount) AS (VALUES
    -- Business Excellence (TPM on the register)
    ('TPM',            'Industrial Engineer',            'MEMBER',           1),
    ('TPM',            'MPICC',                          'SECTION_INCHARGE', 1),
    ('TPM',            'Process Control Manager',        'SECTION_INCHARGE', 1),
    -- Civil & Road Management
    ('CIVIL',          'Geotechnical Engineer',          'MEMBER',           1),
    ('CIVIL',          'Civil Engineer',                 'MEMBER',           1),
    ('CIVIL',          'Hydrogeologist',                 'MEMBER',           1),
    -- PPIC, Geology & Despatch
    ('PPIC',           'Cost Accountant',                'MEMBER',           1),
    -- IT & Digitalization
    ('IT',             'Digital Trainer',                'MEMBER',           1),
    -- Automobile / HEMM: drawn as boxes with a function and no person, and
    -- named in slide 2''s vacancy list, which is the only thing in the deck
    -- that says they are posts rather than section headings.
    ('AUTOMOBILE',     'Tyre Management',                'SECTION_INCHARGE', 1),
    ('AUTOMOBILE',     'Crawling Equipment Management',  'SECTION_INCHARGE', 1),
    ('AUTOMOBILE',     'General Management',             'SECTION_INCHARGE', 1),
    -- ER Mines (Employee Relations on the register)
    ('EMPLOYEE_RELATION', 'IR, PR & Admin',                 'SECTION_INCHARGE', 1),
    ('EMPLOYEE_RELATION', 'Training & Development',         'SECTION_INCHARGE', 1),
    ('EMPLOYEE_RELATION', 'Executive - Timekeeper',         'MEMBER',           1),
    ('MEDICAL',        'Doctor',                         'MEMBER',           1),
    ('UNDERGROUND',    'Head of Underground Mines',      'DEPARTMENT_HEAD',  1)
)
INSERT INTO org_post (org_unit_id, title, post_type, status, remarks, created_by)
SELECT u.org_unit_id, w.title, w.post_type, 'ACTIVE',
       'From the structure deck of 08-12-2026. Department placement read from '
       'the deck rather than stated by it - confirm before relying on it.',
       'migration-186'
  FROM wanted w
  JOIN org_unit u ON u.code = w.unit_code
 WHERE NOT EXISTS (
       SELECT 1 FROM org_post p
        WHERE p.org_unit_id = u.org_unit_id AND lower(p.title) = lower(w.title));

-- Hang each new post off its department head, where that post exists.
UPDATE org_post p
   SET reports_to_post_id = h.post_id
  FROM org_post h
 WHERE p.created_by = 'migration-186'
   AND p.reports_to_post_id IS NULL
   AND h.org_unit_id = p.org_unit_id
   AND h.post_type = 'DEPARTMENT_HEAD'
   AND h.post_id <> p.post_id;

-- ------------------------------------------------------- raise the vacancies
-- Every post with no open holding gets one row. That covers the deck''s
-- sixteen and the seven the register was already carrying without saying so.
INSERT INTO org_post_vacancy (
    post_id, status, reason, vacant_since, since_is_assumed, headcount,
    source, needs_confirming, purpose, created_by)
SELECT p.post_id,
       'OPEN',
       'SANCTIONED_NOT_FILLED',
       CASE WHEN p.created_by = 'migration-186' THEN DATE '2026-12-08'
            ELSE CURRENT_DATE END,
       true,                      -- neither date is the real one; say so
       1,
       CASE WHEN p.created_by = 'migration-186' THEN 'DECK_2026_12_08'
            ELSE 'DERIVED_EMPTY_POST' END,
       true,
       CASE WHEN p.created_by = 'migration-186'
            THEN 'Named as vacant in the structure deck of 08-12-2026.'
            ELSE 'Post exists in the register with nobody in it. Raised so the '
                 'gap is counted rather than merely absent.' END,
       'migration-186'
  FROM org_post p
 WHERE p.status = 'ACTIVE'
   AND NOT EXISTS (SELECT 1 FROM org_post_holding h
                    WHERE h.post_id = p.post_id AND h.valid_to IS NULL)
   AND NOT EXISTS (SELECT 1 FROM org_post_vacancy v
                    WHERE v.post_id = p.post_id
                      AND v.status NOT IN ('FILLED', 'DROPPED'));

-- A unit_code above that matches no org_unit creates nothing, silently and
-- with no error -- which is exactly what happened on the first run of this
-- file, where a truncated 'EMPLOYEE_RELAT' quietly dropped three posts. Fail
-- loudly instead of shipping a short load.
DO $$
DECLARE missing text;
BEGIN
    SELECT string_agg(c, ', ') INTO missing
      FROM (VALUES ('TPM'),('CIVIL'),('PPIC'),('IT'),('AUTOMOBILE'),
                   ('EMPLOYEE_RELATION'),('MEDICAL'),('UNDERGROUND')) AS v(c)
     WHERE NOT EXISTS (SELECT 1 FROM org_unit u WHERE u.code = v.c);
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'org_unit codes not found, so their posts were not '
                        'created: %', missing;
    END IF;
END $$;

GRANT SELECT, INSERT, UPDATE ON org_post_vacancy TO mines_app;
GRANT USAGE, SELECT ON SEQUENCE org_post_vacancy_vacancy_id_seq TO mines_app;
