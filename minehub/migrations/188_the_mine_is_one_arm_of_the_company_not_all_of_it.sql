-- 188: the mine is one arm of the company, not all of it
--
-- The chart had Sukinda Mines as its root, so everybody drawn on it appeared
-- to report to the mines head. That is wrong twice over.
--
-- It is wrong upward: Balasore Alloys is mines, plant and corporate, and the
-- mine sits under Director Operations, who sits with the CFO under the Board.
-- Slide 2 of the structure deck draws exactly that and was dropped from
-- migration 187 as a summary — it is not a summary, it is the only slide that
-- shows what the mine hangs off. Ansuman Bhanja and BRK Padhi are drawn at the
-- same x (5.16), which is the deck saying Padhi reports to him; S. Dabriwala
-- sits in his own column at 0.81 and Dusmanta Barik in his at 12.17.
--
-- And it is wrong sideways: a finance person stationed at the mine reports to
-- the CFO, not to the mines head. Drawing them under Padhi states a reporting
-- line that does not exist. They need a chain of their own, which they only
-- get once the Board is the root rather than the mine.
--
-- So org_unit gains scope. MINE is the default because almost everything here
-- is the mine; CORPORATE and PLANT and SHARED are what this migration is for.
-- It is a column HR maintains, not a derivation from plant code — the picker
-- deliberately does not restrict by plant, and this must not reintroduce that
-- restriction by the back door. Scope says which arm a UNIT belongs to; where
-- a PERSON is stationed stays a fact of the payroll master and is read from
-- there, so somebody who moves does not need this table edited.

SET lock_timeout = '5s';

ALTER TABLE org_unit ADD COLUMN IF NOT EXISTS scope text NOT NULL DEFAULT 'MINE';

ALTER TABLE org_unit DROP CONSTRAINT IF EXISTS org_unit_scope_known;
ALTER TABLE org_unit ADD CONSTRAINT org_unit_scope_known
    CHECK (scope IN ('MINE', 'PLANT', 'CORPORATE', 'SHARED'));

COMMENT ON COLUMN org_unit.scope IS
    'Which arm of Balasore Alloys the unit belongs to: MINE, PLANT, CORPORATE, '
    'or SHARED for a function serving more than one. Maintained by HR. Not a '
    'derivation from plant code, and not a filter on who may hold a post.';

-- The three corporate units. DIVISION rather than DEPARTMENT: they are not
-- departments of the mine, which is the whole point of adding them.
INSERT INTO org_unit (code, name, unit_type, scope, status, created_by, purpose)
SELECT v.code, v.name, 'DIVISION', 'CORPORATE', 'ACTIVE', 'migration-188', v.purpose
  FROM (VALUES
    ('BOARD', 'Board',
     'The board of Balasore Alloys. Drawn so the chart has one top that is '
     'the company rather than the mine.'),
    ('CORPORATE_FINANCE', 'Finance (Corporate)',
     'Finance for the whole company. Finance staff stationed at the mine '
     'report here, not to the mines head.'),
    ('CORPORATE_OPERATIONS', 'Operations (Corporate)',
     'Operations for the whole company. The mine reports here.')
  ) AS v(code, name, purpose)
 WHERE NOT EXISTS (SELECT 1 FROM org_unit u WHERE u.code = v.code);

-- IT serves the mine, the plant and the corporate office from Balasore, which
-- is why most of its people are not mine people. Marking it SHARED is what
-- stops the chart implying they all work for the mine.
UPDATE org_unit SET scope = 'SHARED', updated_at = now()
 WHERE code = 'IT' AND scope <> 'SHARED';

-- The three posts at the top. FUNCTIONAL_HEAD, not DEPARTMENT_HEAD: these are
-- not heads of a department of the mine, and org_post_one_head reserves
-- DEPARTMENT_HEAD for exactly one post per unit.
INSERT INTO org_post (org_unit_id, title, post_type, status, created_by, remarks)
SELECT u.org_unit_id, v.title, 'FUNCTIONAL_HEAD', 'ACTIVE', 'migration-188', v.remarks
  FROM (VALUES
    ('BOARD', 'Board', 'The board, as the deck draws it.'),
    ('CORPORATE_FINANCE', 'Chief Financial Officer',
     'Acting. Finance people at the mine report into this post.'),
    ('CORPORATE_OPERATIONS', 'Director Operations',
     'The mine reports into this post.')
  ) AS v(code, title, remarks)
  JOIN org_unit u ON u.code = v.code
 WHERE NOT EXISTS (SELECT 1 FROM org_post p
                    WHERE p.org_unit_id = u.org_unit_id AND p.title = v.title);

-- CFO and Director Operations hang off the Board.
UPDATE org_post c SET reports_to_post_id = b.post_id, updated_at = now()
  FROM (SELECT p.post_id FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
         WHERE u.code = 'BOARD' AND p.title = 'Board' AND p.status = 'ACTIVE' LIMIT 1) b
 WHERE c.post_id IN (SELECT p.post_id FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
                      WHERE u.code IN ('CORPORATE_FINANCE', 'CORPORATE_OPERATIONS')
                        AND p.status = 'ACTIVE')
   AND c.reports_to_post_id IS DISTINCT FROM b.post_id;

-- The mine, and IT, hang off Director Operations. The mine because the deck
-- aligns Padhi under Bhanja; IT because Barik is drawn in his own column above
-- Padhi, so he is not the mines head's report.
UPDATE org_post c SET reports_to_post_id = d.post_id, updated_at = now()
  FROM (SELECT p.post_id FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
         WHERE u.code = 'CORPORATE_OPERATIONS' AND p.title = 'Director Operations'
           AND p.status = 'ACTIVE' LIMIT 1) d
 WHERE c.post_id IN (SELECT p.post_id FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
                      WHERE p.status = 'ACTIVE'
                        AND ((u.code = 'SUKINDA_MINES' AND p.post_type = 'SITE_HEAD')
                          OR (u.code = 'IT' AND p.post_type = 'DEPARTMENT_HEAD')))
   AND c.reports_to_post_id IS DISTINCT FROM d.post_id;

-- The two people. Both are on the payroll master and neither has ever held a
-- post here, so they need a party row the same way the deck's people did.
INSERT INTO party (party_type, legal_name, status, created_by)
SELECT 'PERSON', v.empname, 'ACTIVE', 'migration-188'
  FROM balcorpdb.v_employee_master v
 WHERE v.empid::text IN ('2802', '3146') AND v.status <> 'Withdrawn'
   AND NOT EXISTS (SELECT 1 FROM party_identity i
                    WHERE i.system = 'SAP' AND i.external_code = v.empid::text);

INSERT INTO party_identity (party_id, system, external_code, is_primary, created_by)
SELECT pa.party_id, 'SAP', v.empid::text, true, 'migration-188'
  FROM balcorpdb.v_employee_master v
  JOIN party pa ON pa.legal_name = v.empname AND pa.created_by = 'migration-188'
 WHERE v.empid::text IN ('2802', '3146') AND v.status <> 'Withdrawn'
   AND NOT EXISTS (SELECT 1 FROM party_identity i
                    WHERE i.system = 'SAP' AND i.external_code = v.empid::text);

-- Unconfirmed, like everything else the deck put here. A drawing is not a
-- person's agreement, and these two sit above the mine, so the mine's HR is
-- not even the right desk to confirm them.
INSERT INTO org_post_holding (post_id, party_id, emp_id, basis, source, valid_from,
                              created_by, remarks)
SELECT p.post_id, i.party_id, v.empid::text, 'SUBSTANTIVE', 'DECK', CURRENT_DATE,
       'migration-188',
       'Structure deck dated 8 December 2026, slide 2. Not confirmed by anybody.'
  FROM (VALUES ('CORPORATE_FINANCE', 'Chief Financial Officer', '2802'),
               ('CORPORATE_OPERATIONS', 'Director Operations', '3146')) AS v(code, title, empid)
  JOIN org_unit u ON u.code = v.code
  JOIN org_post p ON p.org_unit_id = u.org_unit_id AND p.title = v.title AND p.status = 'ACTIVE'
  JOIN party_identity i ON i.system = 'SAP' AND i.external_code = v.empid
 WHERE NOT EXISTS (SELECT 1 FROM org_post_holding h
                    WHERE h.post_id = p.post_id AND h.valid_to IS NULL);

-- The Board post is a body, not a person. It gets no vacancy row: nobody is
-- recruiting for it, and a vacancy that nobody is filling is noise in a list
-- whose whole value is that every row is something to act on.
DELETE FROM org_post_vacancy v
 USING org_post p, org_unit u
 WHERE v.post_id = p.post_id AND p.org_unit_id = u.org_unit_id
   AND u.code = 'BOARD' AND v.status NOT IN ('FILLED', 'DROPPED');

-- Finance at the mine answers to the CFO, not to the mines head. This is the
-- case the whole migration exists for: an accountant sitting at Kaliapani is
-- a mine person by geography and a corporate person by reporting line, and
-- the old chart could only say one of those. Accounts and Finance keep their
-- people and their place; only the line above them changes.
UPDATE org_post c SET reports_to_post_id = f.post_id, updated_at = now()
  FROM (SELECT p.post_id FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
         WHERE u.code = 'CORPORATE_FINANCE' AND p.title = 'Chief Financial Officer'
           AND p.status = 'ACTIVE' LIMIT 1) f
 WHERE c.post_id IN (SELECT p.post_id FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
                      WHERE u.code IN ('ACCOUNTS', 'FINANCE')
                        AND p.post_type = 'DEPARTMENT_HEAD' AND p.status = 'ACTIVE')
   AND c.reports_to_post_id IS DISTINCT FROM f.post_id;

-- The deck names Dusmanta Barik Acting CTO over IT & Digitalization and draws
-- three people under him. He holds nothing here, because the post was already
-- taken by the import's guess — the senior-most grade present, an M6 Dy
-- Manager, picked because somebody had to be picked. The deck names an Asst
-- General Manager and places that same M6 below him, so the two sources are
-- not even in conflict: one is a reading, the other is a drawing.
--
-- So the guess stands down, and only ever a guess: the predicate requires
-- SAP_DERIVED and unconfirmed, so a holding anybody has actually agreed to is
-- untouched and Barik's insert below simply finds no free post.
UPDATE org_post_holding h
   SET valid_to = CURRENT_DATE,
       remarks = concat_ws(' ', h.remarks,
           'Stood down by migration 188: this was the import guessing from grade '
        || 'seniority and nobody had confirmed it. The structure deck of 8 December '
        || '2026 names Dusmanta Kumar Barik Acting CTO over this department.')
  FROM org_post p, org_unit u
 WHERE h.post_id = p.post_id AND p.org_unit_id = u.org_unit_id
   AND u.code = 'IT' AND p.post_type = 'DEPARTMENT_HEAD' AND p.status = 'ACTIVE'
   AND h.valid_to IS NULL AND h.source = 'SAP_DERIVED' AND h.confirmed_at IS NULL;

INSERT INTO party (party_type, legal_name, status, created_by)
SELECT 'PERSON', v.empname, 'ACTIVE', 'migration-188'
  FROM balcorpdb.v_employee_master v
 WHERE v.empid::text = '3014' AND v.status <> 'Withdrawn'
   AND NOT EXISTS (SELECT 1 FROM party_identity i
                    WHERE i.system = 'SAP' AND i.external_code = '3014');

INSERT INTO party_identity (party_id, system, external_code, is_primary, created_by)
SELECT pa.party_id, 'SAP', '3014', true, 'migration-188'
  FROM party pa
 WHERE pa.created_by = 'migration-188'
   AND pa.legal_name = (SELECT empname FROM balcorpdb.v_employee_master WHERE empid::text = '3014')
   AND NOT EXISTS (SELECT 1 FROM party_identity i
                    WHERE i.system = 'SAP' AND i.external_code = '3014');

INSERT INTO org_post_holding (post_id, party_id, emp_id, basis, source, valid_from,
                              created_by, remarks)
SELECT p.post_id, i.party_id, '3014', 'SUBSTANTIVE', 'DECK', CURRENT_DATE, 'migration-188',
       'Structure deck dated 8 December 2026: Acting CTO, IT & Digitalization. '
       'Not confirmed by anybody.'
  FROM org_post p
  JOIN org_unit u ON u.org_unit_id = p.org_unit_id
  JOIN party_identity i ON i.system = 'SAP' AND i.external_code = '3014'
 WHERE u.code = 'IT' AND p.post_type = 'DEPARTMENT_HEAD' AND p.status = 'ACTIVE'
   AND NOT EXISTS (SELECT 1 FROM org_post_holding h
                    WHERE h.post_id = p.post_id AND h.valid_to IS NULL);

DO $$
DECLARE missing text;
BEGIN
    SELECT string_agg(c, ', ') INTO missing
      FROM unnest(ARRAY['BOARD', 'CORPORATE_FINANCE', 'CORPORATE_OPERATIONS']) AS c
     WHERE NOT EXISTS (SELECT 1 FROM org_unit u WHERE u.code = c);
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'corporate units missing after load: %', missing;
    END IF;

    IF EXISTS (SELECT 1 FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
                WHERE u.code = 'SUKINDA_MINES' AND p.post_type = 'SITE_HEAD'
                  AND p.status = 'ACTIVE' AND p.reports_to_post_id IS NULL) THEN
        RAISE EXCEPTION 'the mine still has no parent — it would draw as its own root';
    END IF;

    -- One root, and it must be the Board. Two roots here would mean the
    -- reparenting silently missed, and the chart would look unchanged.
    IF NOT EXISTS (SELECT 1 FROM org_post_holding h
                     JOIN org_post p ON p.post_id = h.post_id
                     JOIN org_unit u ON u.org_unit_id = p.org_unit_id
                    WHERE u.code = 'IT' AND p.post_type = 'DEPARTMENT_HEAD'
                      AND h.valid_to IS NULL AND h.emp_id = '3014') THEN
        RAISE EXCEPTION 'Barik did not land in the IT head post — the old holding may be confirmed';
    END IF;

    IF EXISTS (SELECT 1 FROM org_post p JOIN org_unit u ON u.org_unit_id = p.org_unit_id
                WHERE u.code IN ('ACCOUNTS', 'FINANCE') AND p.post_type = 'DEPARTMENT_HEAD'
                  AND p.status = 'ACTIVE' AND p.reports_to_post_id IN
                      (SELECT p2.post_id FROM org_post p2 JOIN org_unit u2 ON u2.org_unit_id = p2.org_unit_id
                        WHERE u2.code = 'SUKINDA_MINES')) THEN
        RAISE EXCEPTION 'Accounts or Finance still reports to the mine, not the CFO';
    END IF;

    IF (SELECT count(*) FROM org_post WHERE status = 'ACTIVE'
         AND reports_to_post_id IS NULL) <> 1 THEN
        RAISE EXCEPTION 'expected exactly one root post, found %',
            (SELECT count(*) FROM org_post WHERE status = 'ACTIVE' AND reports_to_post_id IS NULL);
    END IF;
END $$;
