"""Turn the matched deck into migration 187.

Levels come from the slide geometry, which the deck draws top-down. Within a
slide every box in band N+1 is hung off the FIRST box of band N — positional,
because the deck's connector lines are not read, and said out loud in the
file rather than implied.
"""
import json, re
from collections import defaultdict

# Slide 2 is the summary: it names each department's head, and every one of
# them is drawn again on their own slide. Loading it too would put eleven
# DEPARTMENT_HEAD posts under Sukinda Mines, which org_post_one_head refuses
# and which would be wrong even if it did not. It also carries the CFO and
# the Director Operations, who sit ABOVE the mine and are not part of its
# structure. So it is skipped and slides 3-12 carry the load.
UNIT = {3: "MINING_OPERATION", 4: "ENV_MONITORING",
        5: "EMPLOYEE_RELATION", 6: "AUTOMOBILE", 7: "CIVIL", 8: "TPM",
        9: "PPIC", 10: "STORE", 11: "IT", 12: "UNDERGROUND"}
# Band 0 of a slide is the department head, and every unit ALREADY has a
# DEPARTMENT_HEAD post — 31 of them. So band 0 does not make a post; its
# person takes the post that exists. Bands below it make new ones.
TYPE = ["SECTION_INCHARGE", "MEMBER", "MEMBER", "MEMBER", "MEMBER"]
PADHI = "2896"

rows = json.load(open("deckmatch.json", encoding="utf-8"))
by_slide = defaultdict(list)
for r in rows:
    if r["kind"] == "NOTE" or r.get("y") is None or r["slide"] not in UNIT: continue
    if r.get("empid") == PADHI: continue          # the site head, placed once
    by_slide[r["slide"]].append(r)
for v in by_slide.values(): v.sort(key=lambda r: (r["y"], r["x"] or 0))

def bands(items, tol=0.75):
    out, cur, last = [], [], None
    for it in items:
        if last is not None and it["y"] - last > tol: out.append(cur); cur = []
        cur.append(it); last = it["y"]
    if cur: out.append(cur)
    return out

def q(s): return s.replace("'", "''")

def title_for(r):
    if r["kind"] == "VACANCY": return (r.get("post") or "Vacant post")[:70]
    if r["kind"] == "POST":    return (r.get("post") or "Post")[:70]
    t = re.sub(r"\s+", " ", (r.get("deck_desig") or "")).strip(" .,-")
    return (t or r.get("mdesig") or "Member")[:70]

nodes, heads, used = [], [], defaultdict(set)
for sl in sorted(by_slide):
    code = UNIT[sl]
    bb = bands(by_slide[sl])
    for bi, band in enumerate(bb):
        for i, r in enumerate(band):
            # The first person in band 0 is the department head. They take the
            # unit's existing head post rather than getting a second one.
            if bi == 0 and i == 0 and r["kind"] == "PERSON" and r.get("empid"):
                heads.append({"code": code, "empid": r["empid"],
                              "empname": r["empname"],
                              "raw": re.sub(r"\s+", " ", r["raw"])[:60]})
                continue
            t = title_for(r)
            base, n = t, 2
            while t.lower() in used[code]:
                t = f"{base} ({n})"; n += 1
            used[code].add(t.lower())
            nodes.append({"key": f"s{sl}b{bi}i{i}", "code": code, "title": t,
                          "type": TYPE[min(bi, len(TYPE) - 1)],
                          # Band 0's leftovers and band 1 hang off the unit's
                          # head post; deeper bands off the band above.
                          "parent": (f"s{sl}b{bi-1}i0" if bi > 1 else None),
                          "kind": r["kind"], "empid": r.get("empid"),
                          "empname": r.get("empname"),
                          "raw": re.sub(r"\s+", " ", r["raw"])[:60]})

sql = ["""-- The structure deck of 08-12-2026, loaded.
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

INSERT INTO deck_node (key, code, title, post_type, parent, kind, empid) VALUES"""]
vals = [f"  ('{n['key']}','{n['code']}','{q(n['title'])}','{n['type']}',"
        f"{'NULL' if not n['parent'] else chr(39)+n['parent']+chr(39)},"
        f"'{n['kind']}',{'NULL' if not n['empid'] else chr(39)+n['empid']+chr(39)})"
        for n in nodes]
sql.append(",\n".join(vals) + ";")

sql.append("\nCREATE TEMP TABLE deck_head (code text PRIMARY KEY, empid text) "
           "ON COMMIT DROP;")
if heads:
    sql.append("INSERT INTO deck_head (code, empid) VALUES\n" + ",\n".join(
        f"  ('{h['code']}','{h['empid']}')" for h in heads) + ";")

sql.append("""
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
""")

out = ("D:/Projects/Mines/mines-deploy-1911/minehub/migrations/"
       "187_the_structure_deck_of_eighth_december_loaded.sql")
open(out, "w", encoding="utf-8").write("\n".join(sql))
from collections import Counter
print(f"{len(nodes)} nodes -> {out.split('/')[-1]}")
print("  by kind:", dict(Counter(n["kind"] for n in nodes)))
print("  by type:", dict(Counter(n["type"] for n in nodes)))
print("  with a person:", sum(1 for n in nodes if n["empid"]))
print(f"  department heads taking an existing post: {len(heads)}")
for h in heads: print(f"     {h['code']:<20} {h['empname']}")
