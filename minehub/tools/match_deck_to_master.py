"""Map the deck onto the payroll master.

Three kinds of box get drawn the same way and mean different things, so they
are separated before anything is matched: a DEPARTMENT title, a VACANT post,
and a PERSON. The first version matched "Mining Operation" and "Tyre
Management" against the staff list as though they were people, which is how
you end up proposing to put a section heading in a post.

Matching runs strongest-first and every result says HOW it matched, because
a trigram guess and an exact hit must never look alike in a list somebody is
about to approve:

  exact        the names are the same
  first+last   first and last name both match, and only one person fits
  initials     "BRK Padhi" -> the one PADHI whose first name starts with B
  fuzzy        trigram similarity, and nobody should trust it unread
"""
import sys, json, re
sys.path.insert(0, "D:/Projects/Mines/mines-deploy-1911/backend")
from app.minehub_db import SessionLocal
from sqlalchemy import text

db = SessionLocal()
master = [dict(r) for r in db.execute(text("""
    SELECT empid::text AS empid, empname, designation, department, location, status
      FROM balcorpdb.v_employee_master""")).mappings()]
for m in master:
    m["_p"] = re.sub(r"[^A-Z ]", " ", m["empname"].upper()).split()

TITLES = {"DR", "MR", "MRS", "MS", "SHRI", "SMT"}
DESIG = {"CHIEF","GM","DGM","AGM","SR","DY","MANAGER","HEAD","HOD","DIRECTOR",
         "CFO","CTO","COO","CEO","ACTING","OFFICER","ENGINEER","INCHARGE",
         "ASST","ASSISTANT","EXECUTIVE","SAFETY","MINES","CONSULTANT","RETAINER",
         "PRESIDENT","JR","FOREMAN","SUPERVISOR","TECHNICIAN","CHEMIST","GEOLOGIST"}

deck = json.load(open("deck.json", encoding="utf-8"))
# A slide's own title names the department — but it is NOT simply the
# topmost box. The legend (HOD / Reportee / Vacant) sits higher and to the
# far right. Taking box zero made the title "Reportee", so the real title was
# never recognised and seven department names were loaded as vacant posts:
# "Automobile/HEMM" became a post inside Automobile. The title is the topmost
# box LEFT of the legend.
def slide_title(s):
    c = [b for b in s["boxes"]
         if b["y"] is not None and b["y"] < 1.2 and (b["x"] or 0) < 11
         and b["t"].upper() not in ("HOD", "REPORTEE", "VACANT")]
    c.sort(key=lambda b: (b["y"], b["x"] or 0))
    return c[0]["t"] if c else ""
titles = {s["slide"]: slide_title(s) for s in deck}

def split_name(txt):
    toks = [t for t in re.sub(r"[^A-Za-z. ]", " ", txt).split() if t.strip(".")]
    if toks and toks[0].rstrip(".").upper() in TITLES: toks = toks[1:]
    name = []
    for t in toks:
        if t.rstrip(".").upper() in DESIG and len(name) >= 2: break
        name.append(t)
        if len(name) >= 4: break
    return " ".join(name), " ".join(toks[len(name):])

def match(nm):
    up = nm.upper().replace(".", "").strip()
    toks = up.split()
    hit = [m for m in master if m["empname"].upper().strip() == up]
    if hit: return hit[0], "exact", 1.0, None
    if len(toks) >= 2:
        first, last = toks[0], toks[-1]
        c = [m for m in master if m["_p"] and m["_p"][0] == first and m["_p"][-1] == last]
        if len(c) == 1: return c[0], "first+last", 0.97, None
        if len(c) > 1:  return c[0], "first+last-ambiguous", 0.6, c[1]["empname"]
        # "BRK Padhi": initials against the one surname that fits
        if 2 <= len(first) <= 4:
            c = [m for m in master if m["_p"] and m["_p"][-1] == last
                 and m["_p"][0][0] == first[0]]
            if len(c) == 1: return c[0], "initials", 0.95, None
            if len(c) > 1:  return c[0], "initials-ambiguous", 0.6, c[1]["empname"]
    # Score the NAME, not the name plus whatever designation words the
    # splitter failed to shear off. "Gautam Kumar Stack Yard" against
    # "GAUTAM KUMAR" scores 0.54 and looks doubtful; "Gautam Kumar" scores
    # 0.99 and is plainly right. A score that punishes the parser instead of
    # the match sends good rows to a human to check and wastes the one
    # resource this whole exercise is short of.
    best = (None, 0.0, None)
    for n in range(min(4, len(toks)), 1, -1):
        cand = " ".join(toks[:n])
        f = db.execute(text("""
            SELECT empid::text AS empid, empname, designation, department,
                   location, status, similarity(upper(empname), upper(:n)) AS s
              FROM balcorpdb.v_employee_master ORDER BY s DESC LIMIT 2"""),
            {"n": cand}).mappings().all()
        if f and f[0]["s"] > best[1]:
            best = (dict(f[0]), f[0]["s"],
                    f[1]["empname"] if len(f) > 1 else None)
    if best[0] and best[1] >= 0.40:
        return best[0], "fuzzy", round(best[1], 2), best[2]
    return None, "none", round(best[1], 2), None

rows = []
for s in deck:
    if s["slide"] == 1: continue
    dept = titles[s["slide"]]
    for b in s["boxes"]:
        t = b["t"].strip()
        if len(t) < 3 or re.fullmatch(r"[\d\s]+", t): continue
        if t == dept: continue                        # the slide's own title
        if t.upper() in ("HOD", "REPORTEE", "VACANT", "BOARD", "DEPARTMENTAL HEADS"):
            continue
        rec = {"slide": s["slide"], "dept": dept, "y": b["y"], "x": b["x"],
               "raw": t[:76]}
        if re.match(r"^\s*(vacant|VACANT)\b", t):
            rec.update(kind="VACANCY",
                       post=re.sub(r"^\s*[Vv][Aa][Cc][Aa][Nn][Tt]\s*\d*\s*[-–]?\s*",
                                   "", t).strip()[:50])
            rows.append(rec); continue
        if re.match(r"^\d+\s+DET", t):                # a note, not a post
            rec.update(kind="NOTE"); rows.append(rec); continue
        nm, desig = split_name(t)
        if len(nm.split()) < 2:
            rec.update(kind="POST", post=t[:50]); rows.append(rec); continue
        m, how, score, runner = match(nm)
        if how == "none":
            # No person of that name: it is a function, not a human.
            rec.update(kind="POST", post=t[:50], deck_name=nm, score=score)
        else:
            rec.update(kind="PERSON", deck_name=nm, deck_desig=desig[:44],
                       match=how, score=score, empid=m["empid"],
                       empname=m["empname"], mdesig=m["designation"],
                       mdept=m["department"], mloc=m["location"],
                       mstatus=m["status"], runner_up=runner)
        rows.append(rec)

json.dump(rows, open("deckmatch.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
from collections import Counter
k = Counter(r["kind"] for r in rows)
print("=== what the deck actually draws ===")
for key in ("PERSON", "VACANCY", "POST", "NOTE"):
    if k[key]: print(f"   {key:<10} {k[key]}")
ppl = [r for r in rows if r["kind"] == "PERSON"]
print(f"\n=== how the {len(ppl)} people matched ===")
for key, n in Counter(r["match"] for r in ppl).most_common():
    print(f"   {key:<22} {n}")
print(f"\n   distinct employees: {len({r['empid'] for r in ppl})}")
print(f"   drawn but no longer employed: "
      f"{len({r['empid'] for r in ppl if r['mstatus']=='Withdrawn'})}")
db.close()
