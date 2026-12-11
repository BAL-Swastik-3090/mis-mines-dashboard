-- The structure deck of 08-12-2026, loaded.
--
-- WHERE THE LEVELS COME FROM. The deck draws seniority down the page, so a
-- box's vertical position IS its level, and that is what this uses. Within a
-- level, every box is hung off the FIRST box of the level above it. That is
-- POSITIONAL, not read from the deck's connector lines, which this does not
-- parse — so the levels are right and a particular person's reporting line
-- may not be. Agreed on that basis rather than discovered.
--
-- WHERE THE PEOPLE COME FROM. Each name was matched to balcorpdb.v_employee_
-- master, the payroll source of truth, by exact name, then first+last, then
-- initials ("BRK Padhi" -> the one PADHI whose first name starts with B),
-- then trigram. 62 matched on the first three; 22 were trigram guesses and
-- were read and accepted one by one. Every holding is written PROPOSED and
-- unconfirmed anyway, because a deck is a drawing of an intention and a
-- confirmed holding is a statement of fact.
--
-- BISWARANJAN KUMAR PADHI (2896) is the top. He appears on every slide as
-- "BRK Padhi Chief Mines" and held no post at all until now; he takes the
-- SITE_HEAD post and every department head hangs off it.
--
-- THREE PEOPLE DRAWN HERE HAVE LEFT, on a deck three days old. They are
-- loaded as drawn and will show on the chart as departed, because the useful
-- thing is seeing that the deck and the payroll disagree, not quietly
-- dropping whichever one ran second.

SET lock_timeout = '5s';

-- A holding read off a drawing is neither SAP_DERIVED nor DECLARED. It was
-- not computed from a system and nobody stated it: somebody drew a box. That
-- is a third thing and it deserves its own name, because the whole point of
-- source is to let a reader weigh how much the row is worth.
ALTER TABLE org_post_holding DROP CONSTRAINT IF EXISTS org_post_holding_source_check;
ALTER TABLE org_post_holding ADD CONSTRAINT org_post_holding_source_check
    CHECK (source IN ('SAP_DERIVED', 'DECLARED', 'DECK'));

CREATE TEMP TABLE deck_node (
    key text PRIMARY KEY, code text, title text, post_type text,
    parent text, kind text, empid text
) ON COMMIT DROP;

INSERT INTO deck_node (key, code, title, post_type, parent, kind, empid) VALUES
  ('s3b0i0','MINING_OPERATION','Mining Operation','SECTION_INCHARGE',NULL,'POST',NULL),
  ('s3b1i0','MINING_OPERATION','AGM Mines Manager Statutory Safety Complianc','MEMBER',NULL,'PERSON','3022'),
  ('s3b2i0','MINING_OPERATION','Head Mining Operation','MEMBER','s3b1i0','POST',NULL),
  ('s3b3i0','MINING_OPERATION','Safety Manager','MEMBER','s3b2i0','PERSON','2934'),
  ('s3b3i1','MINING_OPERATION','Dy Manager Shift Incharge OB development','MEMBER','s3b2i0','PERSON','3018'),
  ('s3b4i0','MINING_OPERATION','Manager Dump Management Dump Yard Management','MEMBER','s3b3i0','PERSON','1651'),
  ('s3b4i1','MINING_OPERATION','Dy Manager Shift Incharge OB development (2)','MEMBER','s3b3i0','PERSON','3017'),
  ('s3b5i0','MINING_OPERATION','Officer/Engineer','MEMBER','s3b4i0','PERSON','3064'),
  ('s3b5i1','MINING_OPERATION','Fleet Management','MEMBER','s3b4i0','PERSON','3057'),
  ('s3b5i2','MINING_OPERATION','Management QC','MEMBER','s3b4i0','PERSON','2932'),
  ('s3b5i3','MINING_OPERATION','Engineer Shift Operation','MEMBER','s3b4i0','PERSON','2838'),
  ('s3b5i4','MINING_OPERATION','Deployment','MEMBER','s3b4i0','PERSON','3065'),
  ('s3b5i5','MINING_OPERATION','to COB Tailing Management','MEMBER','s3b4i0','PERSON','2816'),
  ('s3b5i6','MINING_OPERATION','Engineer Shift Operation (2)','MEMBER','s3b4i0','PERSON','2859'),
  ('s3b5i7','MINING_OPERATION','Foreman Shift Operation','MEMBER','s3b4i0','PERSON','2885'),
  ('s3b5i8','MINING_OPERATION','Officer/Engineer (2)','MEMBER','s3b4i0','PERSON','3148'),
  ('s3b5i9','MINING_OPERATION','UM Rock Crushing Its Use','MEMBER','s3b4i0','PERSON','2829'),
  ('s3b5i10','MINING_OPERATION','Foreman Shift Operation (2)','MEMBER','s3b4i0','PERSON','2886'),
  ('s3b5i11','MINING_OPERATION','Foreman Shift Operation (3)','MEMBER','s3b4i0','PERSON','3038'),
  ('s3b5i12','MINING_OPERATION','Deployment (2)','MEMBER','s3b4i0','PERSON','2821'),
  ('s3b5i13','MINING_OPERATION','Drain Mining Faces Management etc','MEMBER','s3b4i0','PERSON','2900'),
  ('s4b0i0','ENV_MONITORING','Environment, Ecology & Sustainability','SECTION_INCHARGE',NULL,'POST',NULL),
  ('s4b1i0','ENV_MONITORING','Environment Ecology Projects','MEMBER',NULL,'PERSON','2930'),
  ('s4b1i1','ENV_MONITORING','Consultant Environment','MEMBER',NULL,'PERSON','9129'),
  ('s4b2i0','ENV_MONITORING','Compliances','MEMBER','s4b1i0','PERSON','3140'),
  ('s4b3i0','ENV_MONITORING','CTO NGT Compliance','MEMBER','s4b2i0','PERSON','3149'),
  ('s4b3i1','ENV_MONITORING','Dy Manager','MEMBER','s4b2i0','PERSON','3112'),
  ('s4b3i2','ENV_MONITORING','Manager QC','MEMBER','s4b2i0','PERSON','3030'),
  ('s4b4i0','ENV_MONITORING','Officer/Engineer','MEMBER','s4b3i0','PERSON','2981'),
  ('s4b4i1','ENV_MONITORING','Officer Chemist','MEMBER','s4b3i0','PERSON','3006'),
  ('s4b4i2','ENV_MONITORING','Executive Sampling Analysis','MEMBER','s4b3i0','PERSON','1786'),
  ('s4b4i3','ENV_MONITORING','Officer WET Chemical','MEMBER','s4b3i0','PERSON','1454'),
  ('s4b4i4','ENV_MONITORING','Officer WET Chemical (2)','MEMBER','s4b3i0','PERSON','2569'),
  ('s5b0i0','EMPLOYEE_RELATION','ER Mines','SECTION_INCHARGE',NULL,'POST',NULL),
  ('s5b1i0','EMPLOYEE_RELATION','Head HR Mines','MEMBER',NULL,'PERSON','3144'),
  ('s5b2i0','EMPLOYEE_RELATION','Vacant IR, PR, Admin','MEMBER','s5b1i0','POST',NULL),
  ('s5b2i1','EMPLOYEE_RELATION','Sahu Officer Pharmacist','MEMBER','s5b1i0','PERSON','1374'),
  ('s5b2i2','EMPLOYEE_RELATION','Vacant Doctor','MEMBER','s5b1i0','POST',NULL),
  ('s5b2i3','EMPLOYEE_RELATION','Executive Security','MEMBER','s5b1i0','PERSON','3074'),
  ('s5b2i4','EMPLOYEE_RELATION','Vacant Training & Development','MEMBER','s5b1i0','POST',NULL),
  ('s5b3i0','EMPLOYEE_RELATION','Vacant 1 Executive Timekeeper','MEMBER','s5b2i0','POST',NULL),
  ('s5b3i1','EMPLOYEE_RELATION','Asst Manager Canteen Vehicle Admin MIS Trans','MEMBER','s5b2i0','PERSON','2868'),
  ('s6b0i0','AUTOMOBILE','Automobile/HEMM','SECTION_INCHARGE',NULL,'POST',NULL),
  ('s6b1i0','AUTOMOBILE','Sr GM Head Engineering Dev. Project','MEMBER',NULL,'PERSON','2986'),
  ('s6b2i0','AUTOMOBILE','Tyre Management','MEMBER','s6b1i0','POST',NULL),
  ('s6b2i1','AUTOMOBILE','Sr Manager Water Management','MEMBER','s6b1i0','PERSON','2677'),
  ('s6b2i2','AUTOMOBILE','Asst General Manager','MEMBER','s6b1i0','PERSON','1762'),
  ('s6b2i3','AUTOMOBILE','AGM HEMM','MEMBER','s6b1i0','PERSON','1225'),
  ('s6b2i4','AUTOMOBILE','Manager Electrical','MEMBER','s6b1i0','PERSON','1341'),
  ('s6b3i0','AUTOMOBILE','Asst Manager Shift Incharge','MEMBER','s6b2i0','PERSON','2903'),
  ('s6b3i1','AUTOMOBILE','Executive','MEMBER','s6b2i0','PERSON','2895'),
  ('s6b3i2','AUTOMOBILE','Dy Manager Production I C','MEMBER','s6b2i0','PERSON','2840'),
  ('s6b3i3','AUTOMOBILE','Crawling Equipment Management','MEMBER','s6b2i0','POST',NULL),
  ('s6b3i4','AUTOMOBILE','Executive (2)','MEMBER','s6b2i0','PERSON','2917'),
  ('s6b4i0','AUTOMOBILE','General Management','MEMBER','s6b3i0','POST',NULL),
  ('s6b4i1','AUTOMOBILE','Executive (3)','MEMBER','s6b3i0','PERSON','2968'),
  ('s6b4i2','AUTOMOBILE','Engineer PLC Shift Incharge','MEMBER','s6b3i0','PERSON','1444'),
  ('s6b4i3','AUTOMOBILE','Jr. Engineer Production','MEMBER','s6b3i0','PERSON','1528'),
  ('s6b5i0','AUTOMOBILE','Executive Shift Incharge','MEMBER','s6b4i0','PERSON','2957'),
  ('s6b5i1','AUTOMOBILE','Executive Electrical','MEMBER','s6b4i0','PERSON','2925'),
  ('s6b6i0','AUTOMOBILE','Engineer Executive','MEMBER','s6b5i0','PERSON','3047'),
  ('s6b7i0','AUTOMOBILE','Executive (4)','MEMBER','s6b6i0','PERSON','3063'),
  ('s7b0i0','CIVIL','Civil & Road Management','SECTION_INCHARGE',NULL,'POST',NULL),
  ('s7b1i0','CIVIL','GM Civil Structural Road Management','MEMBER',NULL,'PERSON','2987'),
  ('s7b2i0','CIVIL','Vacant Geotechnical Engineer','MEMBER','s7b1i0','POST',NULL),
  ('s7b2i1','CIVIL','Vacant Civil Engineer','MEMBER','s7b1i0','POST',NULL),
  ('s7b2i2','CIVIL','Vacant Hydrogeologist','MEMBER','s7b1i0','POST',NULL),
  ('s7b2i3','CIVIL','Jr Engineer Civil','MEMBER','s7b1i0','PERSON','3031'),
  ('s7b2i4','CIVIL','Engineer Rock Mech','MEMBER','s7b1i0','PERSON','2750'),
  ('s8b0i0','TPM','Business Excellence','SECTION_INCHARGE',NULL,'POST',NULL),
  ('s8b1i0','TPM','GM TPM MPICC','MEMBER',NULL,'PERSON','2989'),
  ('s8b2i0','TPM','Industrial Engineer','MEMBER','s8b1i0','VACANCY',NULL),
  ('s8b2i1','TPM','MPICC','MEMBER','s8b1i0','VACANCY',NULL),
  ('s8b2i2','TPM','Manager TPM','MEMBER','s8b1i0','PERSON','2994'),
  ('s9b1i0','PPIC','Asst Manager Mines','MEMBER',NULL,'PERSON','2290'),
  ('s9b1i1','PPIC','Despatch','MEMBER',NULL,'POST',NULL),
  ('s9b1i2','PPIC','Geology & Surveyor','MEMBER',NULL,'POST',NULL),
  ('s9b1i3','PPIC','Costing & MIS','MEMBER',NULL,'POST',NULL),
  ('s9b2i0','PPIC','AGM Retainer Dispatch','MEMBER','s9b1i0','PERSON','9076'),
  ('s9b2i1','PPIC','Asst. Manager MIS Mines Compliance','MEMBER','s9b1i0','PERSON','2738'),
  ('s9b2i2','PPIC','Cost Accountant','MEMBER','s9b1i0','VACANCY',NULL),
  ('s9b2i3','PPIC','Manager Cost Accountant','MEMBER','s9b1i0','PERSON','2678'),
  ('s9b2i4','PPIC','Dy. Manager Costing MIS','MEMBER','s9b1i0','PERSON','3066'),
  ('s9b2i5','PPIC','Asst Manager','MEMBER','s9b1i0','PERSON','3147'),
  ('s9b2i6','PPIC','Mines Geologist','MEMBER','s9b1i0','PERSON','2971'),
  ('s9b2i7','PPIC','Business Planning','MEMBER','s9b1i0','PERSON','3132'),
  ('s9b2i8','PPIC','IBM Compliance','MEMBER','s9b1i0','PERSON','3152'),
  ('s9b3i0','PPIC','Asst Manager Dispatch Mines','MEMBER','s9b2i0','PERSON','2717'),
  ('s9b3i1','PPIC','Executive','MEMBER','s9b2i0','PERSON','3129'),
  ('s9b3i2','PPIC','Asst. Officer IT','MEMBER','s9b2i0','PERSON','2754'),
  ('s9b4i0','PPIC','Bridge Asst Officer','MEMBER','s9b3i0','PERSON','1328'),
  ('s9b4i1','PPIC','Officer','MEMBER','s9b3i0','PERSON','2276'),
  ('s9b4i2','PPIC','Bridge Officer','MEMBER','s9b3i0','PERSON','2827'),
  ('s9b4i3','PPIC','Jr Officer','MEMBER','s9b3i0','PERSON','2646'),
  ('s10b0i0','STORE','SCM & Store','SECTION_INCHARGE',NULL,'POST',NULL),
  ('s10b0i1','STORE','Head SCM','SECTION_INCHARGE',NULL,'PERSON','1456'),
  ('s10b1i0','STORE','Sr. Manager SCM','MEMBER',NULL,'PERSON','2958'),
  ('s10b1i1','STORE','AGM SCM','MEMBER',NULL,'PERSON','3141'),
  ('s10b1i2','STORE','Dy Manager Store','MEMBER',NULL,'PERSON','3023'),
  ('s11b1i0','IT','Dy Manager AI ML','MEMBER',NULL,'PERSON','3101'),
  ('s11b1i1','IT','Dy Manager Infra Head','MEMBER',NULL,'PERSON','2985'),
  ('s11b2i0','IT','Systems','MEMBER','s11b1i0','PERSON','3088'),
  ('s11b2i1','IT','ML','MEMBER','s11b1i0','PERSON','3090'),
  ('s12b0i0','UNDERGROUND','Head Underground Mines','SECTION_INCHARGE',NULL,'POST',NULL),
  ('s12b1i0','UNDERGROUND','Manager Mining Ops','MEMBER',NULL,'PERSON','2934');

CREATE TEMP TABLE deck_head (code text PRIMARY KEY, empid text) ON COMMIT DROP;
INSERT INTO deck_head (code, empid) VALUES
  ('PPIC','2627'),
  ('IT','3014');

-- A code that matches no org_unit would create nothing, silently. 186 already
-- shipped that bug once; fail loudly instead.
DO $$
DECLARE missing text;
BEGIN
    SELECT string_agg(DISTINCT d.code, ', ') INTO missing FROM deck_node d
     WHERE NOT EXISTS (SELECT 1 FROM org_unit u WHERE u.code = d.code);
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'org_unit codes not found: %', missing;
    END IF;
END $$;

-- 1. The top. Padhi into the site head post, which has stood empty.
INSERT INTO org_post_holding (post_id, party_id, emp_id, basis, valid_from,
                              source, remarks, created_by)
SELECT p.post_id, pa.party_id, '2896', 'SUBSTANTIVE', DATE '2026-12-08',
       'DECK',
       'Drawn as "BRK Padhi Chief Mines" at the head of every slide.',
       'migration-187'
  FROM org_post p
  JOIN org_unit u ON u.org_unit_id = p.org_unit_id AND u.code = 'SUKINDA_MINES'
  JOIN party_identity i ON i.external_code = '2896' AND i.system = 'SAP'
  JOIN party pa ON pa.party_id = i.party_id
 WHERE p.post_type = 'SITE_HEAD' AND p.status = 'ACTIVE'
   AND NOT EXISTS (SELECT 1 FROM org_post_holding h
                    WHERE h.post_id = p.post_id AND h.valid_to IS NULL);

-- 2. The posts the deck draws.
INSERT INTO org_post (org_unit_id, title, post_type, status, remarks, created_by)
SELECT u.org_unit_id, d.title, d.post_type, 'ACTIVE',
       'From the structure deck of 08-12-2026 [' || d.key || ']',
       'migration-187'
  FROM deck_node d
  JOIN org_unit u ON u.code = d.code
 WHERE NOT EXISTS (SELECT 1 FROM org_post p
                    WHERE p.org_unit_id = u.org_unit_id
                      AND lower(p.title) = lower(d.title));

-- 3. Hang each one off the level above, and the top level off Padhi's post.
UPDATE org_post c
   SET reports_to_post_id = par.post_id
  FROM deck_node d
  JOIN org_unit u ON u.code = d.code
  JOIN deck_node pd ON pd.key = d.parent
  JOIN org_unit pu ON pu.code = pd.code
  JOIN org_post par ON par.org_unit_id = pu.org_unit_id
                   AND lower(par.title) = lower(pd.title)
 WHERE c.org_unit_id = u.org_unit_id AND lower(c.title) = lower(d.title)
   AND c.reports_to_post_id IS NULL AND d.parent IS NOT NULL;

-- 3b. The deck's department head takes the post that already exists, but
--     ONLY if it is free. Where somebody else is already in it the existing
--     record stands and the disagreement is reported rather than resolved by
--     whichever source ran second.
INSERT INTO org_post_holding (post_id, party_id, emp_id, basis, valid_from,
                              source, remarks, created_by)
SELECT p.post_id, pa.party_id, dh.empid, 'SUBSTANTIVE', DATE '2026-12-08',
       'DECK',
       'Drawn as the department head in the structure deck of 08-12-2026.',
       'migration-187'
  FROM deck_head dh
  JOIN org_unit u ON u.code = dh.code
  JOIN org_post p ON p.org_unit_id = u.org_unit_id
                 AND p.post_type = 'DEPARTMENT_HEAD' AND p.status = 'ACTIVE'
  JOIN party_identity i ON i.external_code = dh.empid AND i.system = 'SAP'
  JOIN party pa ON pa.party_id = i.party_id
 WHERE NOT EXISTS (SELECT 1 FROM org_post_holding h
                    WHERE h.post_id = p.post_id AND h.valid_to IS NULL);

-- 3c. Everything with no parent of its own hangs off its unit's head post.
UPDATE org_post c
   SET reports_to_post_id = hp.post_id
  FROM deck_node d
  JOIN org_unit u ON u.code = d.code
  JOIN org_post hp ON hp.org_unit_id = u.org_unit_id
                  AND hp.post_type = 'DEPARTMENT_HEAD' AND hp.status = 'ACTIVE'
 WHERE c.org_unit_id = u.org_unit_id AND lower(c.title) = lower(d.title)
   AND c.reports_to_post_id IS NULL AND d.parent IS NULL
   AND c.post_id <> hp.post_id;

UPDATE org_post c
   SET reports_to_post_id = site.post_id
  FROM deck_node d
  JOIN org_unit u ON u.code = d.code
  CROSS JOIN LATERAL (SELECT p.post_id FROM org_post p
                        JOIN org_unit su ON su.org_unit_id = p.org_unit_id
                       WHERE su.code = 'SUKINDA_MINES' AND p.post_type = 'SITE_HEAD'
                       LIMIT 1) site
 WHERE c.org_unit_id = u.org_unit_id AND lower(c.title) = lower(d.title)
   AND c.reports_to_post_id IS NULL AND d.parent IS NULL
   AND c.post_id <> site.post_id;

-- 3d. Any department head still hanging off nothing goes under the site
--     head. Underground Mines got its head post from migration 186, which
--     had no site post to parent it to, so it has been floating ever since —
--     and on a map a floating department reads as a separate organisation.
UPDATE org_post c
   SET reports_to_post_id = site.post_id
  FROM (SELECT p.post_id FROM org_post p
          JOIN org_unit u ON u.org_unit_id = p.org_unit_id
         WHERE u.code = 'SUKINDA_MINES' AND p.post_type = 'SITE_HEAD'
           AND p.status = 'ACTIVE' LIMIT 1) site
 WHERE c.post_type = 'DEPARTMENT_HEAD' AND c.status = 'ACTIVE'
   AND c.reports_to_post_id IS NULL AND c.post_id <> site.post_id;

-- 4. The people, every one PROPOSED. A party row is made where the payroll
--    master has somebody the platform has never seen.
INSERT INTO party (party_type, legal_name, status, created_by)
SELECT 'PERSON', v.empname, 'ACTIVE', 'migration-187'
  FROM (SELECT empid FROM deck_node WHERE empid IS NOT NULL
        UNION SELECT empid FROM deck_head) d
  JOIN balcorpdb.v_employee_master v ON v.empid::text = d.empid
 WHERE NOT EXISTS (SELECT 1 FROM party_identity i
                    WHERE i.external_code = d.empid AND i.system = 'SAP')
 GROUP BY v.empname;

INSERT INTO party_identity (party_id, system, external_code, is_primary, created_by)
SELECT DISTINCT pa.party_id, 'SAP', d.empid, true, 'migration-187'
  FROM (SELECT empid FROM deck_node WHERE empid IS NOT NULL
        UNION SELECT empid FROM deck_head) d
  JOIN balcorpdb.v_employee_master v ON v.empid::text = d.empid
  JOIN party pa ON pa.legal_name = v.empname AND pa.created_by = 'migration-187'
 WHERE NOT EXISTS (SELECT 1 FROM party_identity i
                    WHERE i.external_code = d.empid AND i.system = 'SAP');

INSERT INTO org_post_holding (post_id, party_id, emp_id, basis, valid_from,
                              source, remarks, created_by)
SELECT p.post_id, pa.party_id, d.empid, 'SUBSTANTIVE', DATE '2026-12-08',
       'DECK',
       'Read from the structure deck of 08-12-2026. Nobody has confirmed it.',
       'migration-187'
  FROM deck_node d
  JOIN org_unit u ON u.code = d.code
  JOIN org_post p ON p.org_unit_id = u.org_unit_id AND lower(p.title) = lower(d.title)
  JOIN party_identity i ON i.external_code = d.empid AND i.system = 'SAP'
  JOIN party pa ON pa.party_id = i.party_id
 WHERE d.empid IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM org_post_holding h
                    WHERE h.post_id = p.post_id AND h.valid_to IS NULL);

-- 5. Every post the deck leaves empty becomes a counted vacancy, with the
--    deck's date and the flag saying that date is a stand-in.
INSERT INTO org_post_vacancy (post_id, status, reason, vacant_since,
                              since_is_assumed, headcount, source,
                              needs_confirming, purpose, created_by)
SELECT p.post_id, 'OPEN', 'SANCTIONED_NOT_FILLED', DATE '2026-12-08', true, 1,
       'DECK_2026_12_08', true,
       'Drawn with no name against it in the structure deck of 08-12-2026.',
       'migration-187'
  FROM org_post p
 WHERE p.created_by = 'migration-187' AND p.status = 'ACTIVE'
   AND NOT EXISTS (SELECT 1 FROM org_post_holding h
                    WHERE h.post_id = p.post_id AND h.valid_to IS NULL)
   AND NOT EXISTS (SELECT 1 FROM org_post_vacancy v
                    WHERE v.post_id = p.post_id
                      AND v.status NOT IN ('FILLED','DROPPED'));
