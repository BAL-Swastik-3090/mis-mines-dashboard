"""The organisation: departments, posts, and who holds them.

Reading is the point of this screen. Every other module on the platform is
about to need an accountable person — inventory most of all, where the whole
design rests on being able to say "this is held against your department" and
"this has gone to your head of department" — and none of them can ask that
question of a free-text name.

Two habits worth knowing before reading the handlers:

A PROPOSAL IS NOT A HOLDER. The SAP import proposes a head from grade
seniority. Until somebody with org.manage confirms it, the API reports the
post as vacant and carries the proposal separately, so a caller that wants
"who is accountable" cannot accidentally read a guess.

A CHANGE CLOSES, IT DOES NOT OVERWRITE. Replacing a holder dates the old row
out and inserts a new one. A material case raised eighteen months ago can then
still name the person who was accountable when it was raised.
"""
from __future__ import annotations

import re
from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.minehub_db import get_minehub_db
from app.services import access as access_svc

router = APIRouter(prefix="/api/organisation", tags=["Organisation"])

VIEW = "org.view"
MANAGE = "org.manage"

POST_TYPES = ("SITE_HEAD", "FUNCTIONAL_HEAD", "DEPARTMENT_HEAD",
              "SECTION_INCHARGE", "MATERIAL_CUSTODIAN", "MEMBER")
DOMAINS = ("MATERIAL", "EQUIPMENT", "MANPOWER", "STATUTORY",
           "BUDGET", "PRODUCTION", "SAFETY", "DATA")
UNIT_TYPES = ("SITE", "DIVISION", "DEPARTMENT", "SECTION")


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


def _require(db: Session, request: Request, code: str) -> None:
    if not access_svc.has_permission(db, _actor(request), code):
        raise HTTPException(403, f"This needs the '{code}' permission.")


# ---------------------------------------------------------------------------
# The structure
# ---------------------------------------------------------------------------
@router.get("/units")
def units(request: Request, include_retired: bool = Query(False),
          db: Session = Depends(get_db),
          pg: Session = Depends(get_minehub_db)) -> dict:
    """Every unit, with its headcount, its head and what it answers for.

    Flat, with parent_id, rather than nested: the client draws the tree, and a
    flat list is also what the filter dropdowns on every other screen want.
    Nesting it here would mean sending it twice.
    """
    _require(db, request, VIEW)

    rows = [dict(r) for r in pg.execute(text("""
        WITH headcount AS (
            SELECT org_unit_id, count(*) AS people
              FROM party_employment
             WHERE valid_to IS NULL AND org_unit_id IS NOT NULL
             GROUP BY org_unit_id
        ),
        head AS (
            SELECT p.org_unit_id,
                   p.post_id,
                   p.title AS post_title,
                   h.holding_id,
                   h.emp_id,
                   h.source,
                   h.confirmed_at,
                   h.derived_note,
                   -- The master is the source of truth for who an employee
                   -- is; minehub.party is a September import that was never
                   -- re-read. Fall back to it only when the id resolves
                   -- nowhere, because a name is better than a bare number.
                   COALESCE(v.empname, pa.legal_name) AS person,
                   COALESCE(
                       (SELECT e2.designation FROM party_employment e2
                         WHERE e2.party_id = pa.party_id AND e2.valid_to IS NULL
                         ORDER BY e2.valid_from DESC LIMIT 1),
                       v.designation) AS person_designation,
                   -- The payroll's word on whether they still work here.
                   -- Two people were sitting in posts on this chart months
                   -- after leaving, and nothing on the screen said so.
                   (v.status = 'Withdrawn') AS person_left,
                   (v.empid IS NULL AND h.emp_id IS NOT NULL) AS person_unknown
              FROM org_post p
              LEFT JOIN org_post_holding h
                     ON h.post_id = p.post_id AND h.valid_to IS NULL
                    AND h.basis = 'SUBSTANTIVE'
              LEFT JOIN party pa ON pa.party_id = h.party_id
              LEFT JOIN balcorpdb.v_employee_master v
                     ON v.empid::text = h.emp_id
             WHERE p.status = 'ACTIVE'
               AND p.post_type IN ('DEPARTMENT_HEAD', 'SITE_HEAD')
        )
        SELECT u.org_unit_id, u.code, u.name, u.parent_id, u.unit_type,
               u.status, u.purpose, u.sort_order, u.scope,
               pl.code AS plant_code, pl.name AS plant_name,
               COALESCE(c.people, 0) AS people,
               hd.post_id, hd.post_title, hd.holding_id, hd.person AS head_name,
               hd.person_left AS head_left, hd.person_unknown AS head_unknown,
               hd.person_designation AS head_designation,
               hd.emp_id AS head_emp_id, hd.confirmed_at IS NOT NULL AS head_confirmed,
               hd.source AS head_source, hd.derived_note AS head_note,
               (SELECT count(*) FROM org_post p2
                 WHERE p2.org_unit_id = u.org_unit_id AND p2.status = 'ACTIVE') AS posts,
               (SELECT count(*) FROM org_accountability a
                 WHERE a.org_unit_id = u.org_unit_id AND a.status = 'ACTIVE') AS accountabilities,
               -- Open vacancies, and how long the longest-standing has been
               -- open. The count says there is a gap; the age is what makes
               -- anybody do something about it.
               (SELECT count(*) FROM org_post_vacancy v
                  JOIN org_post vp ON vp.post_id = v.post_id
                 WHERE vp.org_unit_id = u.org_unit_id
                   AND v.status NOT IN ('FILLED', 'DROPPED')) AS vacancies,
               (SELECT max(CURRENT_DATE - v.vacant_since) FROM org_post_vacancy v
                  JOIN org_post vp ON vp.post_id = v.post_id
                 WHERE vp.org_unit_id = u.org_unit_id
                   AND v.status NOT IN ('FILLED', 'DROPPED')) AS vacancy_oldest_days,
               (SELECT string_agg(s.external_label, ' | ' ORDER BY s.external_label)
                  FROM org_unit_source s
                 WHERE s.org_unit_id = u.org_unit_id AND s.system = 'SAP_DEPT') AS sap_labels
          FROM org_unit u
          LEFT JOIN plant pl ON pl.plant_id = u.plant_id
          LEFT JOIN headcount c ON c.org_unit_id = u.org_unit_id
          LEFT JOIN head hd ON hd.org_unit_id = u.org_unit_id
         WHERE (:all OR u.status = 'ACTIVE')
         ORDER BY u.sort_order, u.name
    """), {"all": include_retired}).mappings()]

    # A head that nobody has confirmed is reported as no head at all, with the
    # proposal kept beside it. The screen can then show "proposed" without any
    # caller mistaking it for the answer.
    for r in rows:
        if r["head_name"] and not r["head_confirmed"]:
            r["proposed_head"] = {"name": r["head_name"], "emp_id": r["head_emp_id"],
                                  "note": r["head_note"], "holding_id": r["holding_id"]}
            r["head_name"] = None
            r["head_emp_id"] = None
        else:
            r["proposed_head"] = None

    return {
        "units": rows,
        "summary": {
            "units": len(rows),
            "people": sum(r["people"] for r in rows),
            "with_head": sum(1 for r in rows if r["head_name"]),
            "proposed": sum(1 for r in rows if r["proposed_head"]),
            "vacant": sum(1 for r in rows
                          if r["unit_type"] != "SITE" and not r["head_name"]
                          and not r["proposed_head"]),
        },
    }


@router.get("/units/{unit_id}")
def unit(unit_id: int, request: Request,
         db: Session = Depends(get_db),
         pg: Session = Depends(get_minehub_db)) -> dict:
    """One unit in full: its posts, its people, what it answers for."""
    _require(db, request, VIEW)

    row = pg.execute(text("""
        SELECT u.org_unit_id, u.code, u.name, u.parent_id, u.unit_type, u.status,
               u.purpose, pl.code AS plant_code, pl.name AS plant_name,
               parent.name AS parent_name
          FROM org_unit u
          LEFT JOIN plant pl ON pl.plant_id = u.plant_id
          LEFT JOIN org_unit parent ON parent.org_unit_id = u.parent_id
         WHERE u.org_unit_id = :id
    """), {"id": unit_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such unit.")

    posts = [dict(r) for r in pg.execute(text("""
        SELECT p.post_id, p.title, p.post_type, p.status, p.remarks,
               p.reports_to_post_id, rp.title AS reports_to_title,
               ru.name AS reports_to_unit,
               h.holding_id, h.emp_id, h.basis, h.valid_from, h.source,
               h.derived_note, h.confirmed_by, h.confirmed_at,
               pa.party_id,
               COALESCE(v.empname, pa.legal_name) AS person,
               -- The September import holds 69 emails against the master's
               -- 642, and some of the 69 disagree with it. Prefer the master.
               COALESCE(NULLIF(v.email, 'NA'), pa.email) AS email,
               pa.phone,
               (v.status = 'Withdrawn') AS person_left,
               (v.empid IS NULL AND h.emp_id IS NOT NULL) AS person_unknown,
               v.department AS person_department,
               -- HR owns the mines structure; the master only knows what
               -- payroll was told. So a designation HR maintains here wins,
               -- and the master fills the gap when they have not set one.
               COALESCE(
                   (SELECT e.designation FROM party_employment e
                     WHERE e.party_id = pa.party_id AND e.valid_to IS NULL
                     ORDER BY e.valid_from DESC LIMIT 1),
                   v.designation) AS designation
          FROM org_post p
          LEFT JOIN org_post rp ON rp.post_id = p.reports_to_post_id
          LEFT JOIN org_unit ru ON ru.org_unit_id = rp.org_unit_id
          LEFT JOIN org_post_holding h
                 ON h.post_id = p.post_id AND h.valid_to IS NULL
          LEFT JOIN party pa ON pa.party_id = h.party_id
          LEFT JOIN balcorpdb.v_employee_master v ON v.empid::text = h.emp_id
         WHERE p.org_unit_id = :id
         ORDER BY CASE p.post_type
                    WHEN 'SITE_HEAD' THEN 1 WHEN 'FUNCTIONAL_HEAD' THEN 2
                    WHEN 'DEPARTMENT_HEAD' THEN 3 WHEN 'SECTION_INCHARGE' THEN 4
                    WHEN 'MATERIAL_CUSTODIAN' THEN 5 ELSE 6 END,
                  p.title, h.basis
    """), {"id": unit_id}).mappings()]

    people = [dict(r) for r in pg.execute(text("""
        SELECT pa.party_id, pa.legal_name AS name, e.designation, e.employment_type,
               e.valid_from AS since,
               (SELECT i.external_code FROM party_identity i
                 WHERE i.party_id = pa.party_id AND i.system = 'SAP'
                 ORDER BY i.is_primary DESC LIMIT 1) AS emp_id,
               emp.legal_name AS employer
          FROM party_employment e
          JOIN party pa ON pa.party_id = e.party_id
          JOIN party emp ON emp.party_id = e.employer_party_id
         WHERE e.org_unit_id = :id AND e.valid_to IS NULL
         ORDER BY pa.legal_name
    """), {"id": unit_id}).mappings()]

    accountability = [dict(r) for r in pg.execute(text("""
        SELECT a.accountability_id, a.domain, a.scope_system, a.scope_ref,
               a.description, a.status, a.post_id, p.title AS post_title
          FROM org_accountability a
          LEFT JOIN org_post p ON p.post_id = a.post_id
         WHERE a.org_unit_id = :id
         ORDER BY a.domain
    """), {"id": unit_id}).mappings()]

    history = [dict(r) for r in pg.execute(text("""
        SELECT h.holding_id, h.post_id, p.title AS post_title, pa.legal_name AS person,
               h.emp_id, h.basis, h.valid_from, h.valid_to, h.source,
               h.confirmed_by, h.confirmed_at, h.remarks
          FROM org_post_holding h
          JOIN org_post p ON p.post_id = h.post_id
          JOIN party pa ON pa.party_id = h.party_id
         WHERE p.org_unit_id = :id AND h.valid_to IS NOT NULL
         ORDER BY h.valid_to DESC, h.valid_from DESC
         LIMIT 50
    """), {"id": unit_id}).mappings()]

    labels = [dict(r) for r in pg.execute(text("""
        SELECT org_unit_source_id, system, external_label, note
          FROM org_unit_source WHERE org_unit_id = :id
         ORDER BY system, external_label
    """), {"id": unit_id}).mappings()]

    return {"unit": dict(row), "posts": posts, "people": people,
            "accountability": accountability, "history": history, "labels": labels}


@router.get("/chart")
def chart(request: Request,
          db: Session = Depends(get_db),
          pg: Session = Depends(get_minehub_db)) -> dict:
    """The organisation as posts and the people in them.

    /units draws departments, which is two levels deep and always will be —
    the depth of this place lives in org_post, seven levels of it since the
    structure deck was loaded. A chart of departments cannot show a shift
    incharge reporting to a mines manager, and that is most of what an
    organisation chart is for.

    Balasore Alloys is mines, plant and corporate, so the tree does not all
    hang off the mine: a finance person stationed at Kaliapani reports to the
    CFO, and drawing them under the mines head would state a line that does
    not exist. unit_scope says which arm a unit belongs to; away_from_mine
    says the person is not stationed at the mine, which is a different
    question with a different answer and is read from the payroll master.

    Identity comes from the payroll master: name, and whether they still work
    here. Designation prefers what HR maintains in minehub and falls back to
    the master. Everything the screen needs to be honest about a node —
    proposed, departed, vacant, how long vacant — is returned, because a
    chart that quietly draws all of those the same way is worse than a list.
    """
    _require(db, request, VIEW)

    rows = [dict(r) for r in pg.execute(text("""
        SELECT p.post_id, p.title, p.post_type, p.reports_to_post_id, p.is_body,
               p.functional_reports_to_post_id,
               fp.title AS functional_title,
               COALESCE(fv.empname, fpa.legal_name) AS functional_person,
               u.org_unit_id, u.name AS unit, u.code AS unit_code, u.scope AS unit_scope,
               -- Where somebody is stationed is a fact of the payroll master,
               -- not of this unit. A person at Balasore inside a mine
               -- department is still not a mine person, and that is exactly
               -- the case the chart has to be able to show.
               (v.location IS NOT NULL AND v.location NOT ILIKE '%Sukinda Mines%')
                   AS away_from_mine,
               h.holding_id, h.emp_id, h.basis, h.source,
               h.confirmed_at IS NOT NULL AS confirmed,
               COALESCE(v.empname, pa.legal_name) AS person,
               (v.status = 'Withdrawn')                    AS person_left,
               (v.empid IS NULL AND h.emp_id IS NOT NULL)  AS person_unknown,
               COALESCE(
                   (SELECT e.designation FROM party_employment e
                     WHERE e.party_id = pa.party_id AND e.valid_to IS NULL
                     ORDER BY e.valid_from DESC LIMIT 1),
                   v.designation) AS designation,
               v.location,
               vac.vacancy_id, vac.vacant_since, vac.since_is_assumed,
               CURRENT_DATE - vac.vacant_since AS vacant_days
          FROM org_post p
          JOIN org_unit u ON u.org_unit_id = p.org_unit_id
          -- The substantive holder is the one the chart draws. Acting and
          -- additional charge sit alongside and would double every box.
          LEFT JOIN org_post_holding h
                 ON h.post_id = p.post_id AND h.valid_to IS NULL
                AND h.basis = 'SUBSTANTIVE'
          LEFT JOIN party pa ON pa.party_id = h.party_id
          LEFT JOIN balcorpdb.v_employee_master v ON v.empid::text = h.emp_id
          LEFT JOIN org_post_vacancy vac
                 ON vac.post_id = p.post_id
                AND vac.status NOT IN ('FILLED', 'DROPPED')
          -- The dotted line's far end, resolved for the label. Not recursed
          -- into: following both lines does not give you a tree.
          LEFT JOIN org_post fp ON fp.post_id = p.functional_reports_to_post_id
          LEFT JOIN org_post_holding fh
                 ON fh.post_id = fp.post_id AND fh.valid_to IS NULL
                AND fh.basis = 'SUBSTANTIVE'
          LEFT JOIN party fpa ON fpa.party_id = fh.party_id
          LEFT JOIN balcorpdb.v_employee_master fv ON fv.empid::text = fh.emp_id
         WHERE p.status = 'ACTIVE'
         ORDER BY u.name, p.title
    """)).mappings()]

    # A body is never vacant: empty is its normal state, so counting it as a
    # gap would quietly inflate every number this page is read for.
    seats = [r for r in rows if not r["is_body"]]
    held = sum(1 for r in seats if r["person"])

    # Posts hanging off nothing. There should be exactly one — the top — and
    # any others are branches the chart cannot reach from it. Counted and
    # returned rather than left for somebody to notice.
    ids = {r["post_id"] for r in rows}
    adrift = [r for r in rows
              if r["reports_to_post_id"] is None or r["reports_to_post_id"] not in ids]

    # The post the chart should open on. Not the root: the root is the Board,
    # and this is the mine's dashboard — somebody opening it wants the mine,
    # with the company above it reachable rather than in the way.
    opens_on = next(
        (r["post_id"] for r in rows
         if r["unit_code"] == "SUKINDA_MINES" and r["post_type"] == "SITE_HEAD"),
        next((r["post_id"] for r in rows if r["reports_to_post_id"] is None), None),
    )

    return {
        "posts": rows,
        "opens_on": opens_on,
        "summary": {
            "posts": len(rows),
            "filled": held,
            "vacant": len(seats) - held,
            "bodies": len(rows) - len(seats),
            "confirmed": sum(1 for r in rows if r["confirmed"]),
            "departed": sum(1 for r in rows if r["person_left"]),
            "away_from_mine": sum(1 for r in rows if r["away_from_mine"]),
            "outside_the_mine": sum(1 for r in rows if r["unit_scope"] != "MINE"),
            "functional_lines": sum(
                1 for r in rows if r["functional_reports_to_post_id"]),
            "disconnected": max(0, len(adrift) - 1),
        },
    }


@router.get("/gaps")
def gaps(request: Request,
         db: Session = Depends(get_db),
         pg: Session = Depends(get_minehub_db)) -> dict:
    """What is not written down yet.

    Deliberately the whole list rather than a count. A screen that says "12
    departments have no head" and does not say which twelve gives nobody
    anything to do.
    """
    _require(db, request, VIEW)

    no_head = [dict(r) for r in pg.execute(text("""
        SELECT u.org_unit_id, u.name, u.unit_type,
               (SELECT count(*) FROM party_employment e
                 WHERE e.org_unit_id = u.org_unit_id AND e.valid_to IS NULL) AS people
          FROM org_unit u
         WHERE u.status = 'ACTIVE'
           AND NOT EXISTS (
                SELECT 1 FROM org_post p
                  JOIN org_post_holding h ON h.post_id = p.post_id
                 WHERE p.org_unit_id = u.org_unit_id AND p.status = 'ACTIVE'
                   AND p.post_type IN ('DEPARTMENT_HEAD', 'SITE_HEAD')
                   AND h.valid_to IS NULL AND h.confirmed_at IS NOT NULL)
         ORDER BY people DESC, u.name
    """)).mappings()]

    unconfirmed = [dict(r) for r in pg.execute(text("""
        SELECT h.holding_id, u.org_unit_id, u.name AS unit, p.title AS post,
               pa.legal_name AS person, h.emp_id, h.derived_note
          FROM org_post_holding h
          JOIN org_post p ON p.post_id = h.post_id
          JOIN org_unit u ON u.org_unit_id = p.org_unit_id
          JOIN party pa ON pa.party_id = h.party_id
         WHERE h.valid_to IS NULL AND h.confirmed_at IS NULL
         ORDER BY u.name
    """)).mappings()]

    no_material_owner = [dict(r) for r in pg.execute(text("""
        SELECT u.org_unit_id, u.name,
               (SELECT count(*) FROM party_employment e
                 WHERE e.org_unit_id = u.org_unit_id AND e.valid_to IS NULL) AS people
          FROM org_unit u
         WHERE u.status = 'ACTIVE' AND u.unit_type = 'DEPARTMENT'
           AND NOT EXISTS (SELECT 1 FROM org_accountability a
                            WHERE a.org_unit_id = u.org_unit_id
                              AND a.domain = 'MATERIAL' AND a.status = 'ACTIVE')
         ORDER BY people DESC, u.name
    """)).mappings()]

    unscoped_material = [dict(r) for r in pg.execute(text("""
        SELECT a.accountability_id, u.org_unit_id, u.name AS unit, a.description
          FROM org_accountability a
          JOIN org_unit u ON u.org_unit_id = a.org_unit_id
         WHERE a.domain = 'MATERIAL' AND a.status = 'ACTIVE'
           AND (a.scope_system IS NULL OR a.scope_ref IS NULL OR a.scope_ref = '')
         ORDER BY u.name
    """)).mappings()]

    unmapped = [dict(r) for r in pg.execute(text("""
        SELECT u.org_unit_id, u.name
          FROM org_unit u
         WHERE u.status = 'ACTIVE' AND u.unit_type IN ('DEPARTMENT', 'SECTION')
           AND NOT EXISTS (SELECT 1 FROM org_unit_source s
                            WHERE s.org_unit_id = u.org_unit_id AND s.system = 'SAP_DEPT')
         ORDER BY u.name
    """)).mappings()]

    return {"no_head": no_head, "unconfirmed": unconfirmed,
            "no_material_owner": no_material_owner,
            "unscoped_material": unscoped_material,
            "unmapped_to_sap": unmapped}


@router.get("/people")
def people(request: Request,
           q: str = Query("", max_length=80),
           unit_id: int | None = Query(None),
           limit: int = Query(40, ge=1, le=200),
           db: Session = Depends(get_db),
           pg: Session = Depends(get_minehub_db)) -> list[dict]:
    """Search for a person to put in a post.

    SEARCHES THE PAYROLL MASTER, NOT OUR COPY OF IT. This used to read
    minehub.party, which is a September import holding 483 active people
    against the master's 968 — so 721 people who work here could not be put
    in any post, and whether you could be picked depended on whether you
    happened to be in a spreadsheet three months ago.

    Nothing is filtered by plant, location or cost centre, deliberately.
    People work across the mine and the plant, and a picker that decides in
    advance who is eligible is the same bug as the import, just better
    disguised.

    Each hit carries the posts that person already holds, because nothing in
    the schema stops one person holding two and twelve people currently do.
    Without it the picker is a trap: you fill a post, the chart draws them in
    both places, and nothing says why.

    Identity — empid and name — comes from the master and is not editable
    here. Designation and department prefer whatever HR maintains in minehub
    and fall back to the master, because HR owns the mines structure and the
    master only knows what payroll was told.
    """
    _require(db, request, VIEW)

    return [dict(r) for r in pg.execute(text("""
        SELECT v.empid::text AS emp_id,
               v.empname     AS name,
               pa.party_id,
               COALESCE(e.designation, v.designation) AS designation,
               COALESCE(u.name, v.department)         AS unit,
               u.org_unit_id,
               v.location,
               (pa.party_id IS NULL) AS is_new,
               -- Where they already sit. Nothing stops one person holding two
               -- posts and twelve people currently do, so a picker that does
               -- not say so is how a thirteenth happens: you put somebody in
               -- a post, they appear twice on the chart, and no screen
               -- anywhere mentions the first one.
               COALESCE((
                   SELECT json_agg(json_build_object(
                              'post_id', hp.post_id,
                              'title',   hp.title,
                              'unit',    hu.name) ORDER BY hu.name, hp.title)
                     FROM org_post_holding hh
                     JOIN org_post hp ON hp.post_id = hh.post_id AND hp.status = 'ACTIVE'
                     JOIN org_unit hu ON hu.org_unit_id = hp.org_unit_id
                    WHERE hh.emp_id = v.empid::text AND hh.valid_to IS NULL
               ), '[]'::json) AS holdings
          FROM balcorpdb.v_employee_master v
          -- Joined on the SAP code, not the name: two people share a name
          -- often enough, and a name join silently puts the wrong person in
          -- a post.
          LEFT JOIN party_identity i
                 ON i.external_code = v.empid::text AND i.system = 'SAP'
          LEFT JOIN party pa ON pa.party_id = i.party_id
          LEFT JOIN party_employment e
                 ON e.party_id = pa.party_id AND e.valid_to IS NULL
          LEFT JOIN org_unit u ON u.org_unit_id = e.org_unit_id
         WHERE v.status <> 'Withdrawn'
           AND (:q = '' OR v.empname ILIKE '%' || :q || '%'
                        OR v.empid::text ILIKE :q || '%')
           AND (CAST(:unit AS bigint) IS NULL OR e.org_unit_id = CAST(:unit AS bigint))
         ORDER BY v.empname
         LIMIT :lim
    """), {"q": q.strip(), "unit": unit_id, "lim": limit}).mappings()]


# ---------------------------------------------------------------------------
# Changing it
# ---------------------------------------------------------------------------
@router.post("/units")
def create_unit(request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, MANAGE)

    name = (body.get("name") or "").strip()
    code = (body.get("code") or "").strip().upper().replace(" ", "_")
    unit_type = (body.get("unit_type") or "DEPARTMENT").upper()
    if not name:
        raise HTTPException(400, "A unit needs a name.")
    if unit_type not in UNIT_TYPES:
        raise HTTPException(400, f"unit_type must be one of {', '.join(UNIT_TYPES)}.")
    if not code:
        code = "".join(ch if ch.isalnum() else "_" for ch in name.upper())[:40].strip("_")

    exists = pg.execute(text("SELECT name FROM org_unit WHERE code = :c"),
                        {"c": code}).scalar()
    if exists:
        raise HTTPException(409, f"'{code}' is already used by {exists}.")

    row = pg.execute(text("""
        INSERT INTO org_unit (code, name, parent_id, unit_type, plant_id, purpose,
                              sort_order, created_by)
        VALUES (:c, :n, :p, :t, :pl, NULLIF(:pu, ''), COALESCE(:so, 100), :by)
        RETURNING org_unit_id
    """), {"c": code, "n": name, "p": body.get("parent_id"), "t": unit_type,
           "pl": body.get("plant_id"), "pu": (body.get("purpose") or "").strip(),
           "so": body.get("sort_order"), "by": _actor(request)}).scalar()
    pg.commit()
    return {"org_unit_id": row, "code": code}


@router.patch("/units/{unit_id}")
def update_unit(unit_id: int, request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Change anything about a unit: name, code, kind, arm, parent, purpose.

    The code IS editable, which it was not before. Nothing looks a unit up by
    a particular code at runtime — the only two places that touch it are
    checking a new one is free — so refusing the edit was protecting a rule
    that did not exist, and leaving HR with a department permanently named
    after whatever the September import called it.

    What does quote codes is migration files, which have already run, and any
    migration written later. So a rename is allowed and validated, not
    silently blocked; the dialog says what the code is for.
    """
    _require(db, request, MANAGE)

    code = (body.get("code") or "").strip().upper()
    if "code" in body:
        if not code:
            raise HTTPException(400, "A department needs a code.")
        if not re.fullmatch(r"[A-Z0-9_]{2,40}", code):
            raise HTTPException(400, "A code is 2-40 characters: capitals, "
                                     "numbers and underscores only.")
        clash = pg.execute(text("""SELECT name FROM org_unit
                                    WHERE code = :c AND org_unit_id <> :id"""),
                           {"c": code, "id": unit_id}).scalar()
        if clash:
            raise HTTPException(409, f"{clash} already uses that code.")

    scope = (body.get("scope") or "").strip().upper()
    if scope and scope not in ("MINE", "PLANT", "CORPORATE", "SHARED"):
        raise HTTPException(400, "scope must be MINE, PLANT, CORPORATE or SHARED.")

    # Retiring a department that still holds posts hides it from the list
    # while the chart goes on drawing it — two screens disagreeing about
    # whether it exists. Empty it first.
    if (body.get("status") or "").strip().upper() == "INACTIVE":
        held = pg.execute(text(
            "SELECT (SELECT count(*) FROM org_post p "
            "         WHERE p.org_unit_id = :id AND p.status = \'ACTIVE\') AS posts, "
            "       (SELECT count(*) FROM org_unit c "
            "         WHERE c.parent_id = :id AND c.status = \'ACTIVE\') AS children"
        ), {"id": unit_id}).mappings().first()
        bits = []
        if held["posts"]:
            bits.append(f"{held['posts']} post" + ("s" if held["posts"] > 1 else ""))
        if held["children"]:
            bits.append(f"{held['children']} sub-department"
                        + ("s" if held["children"] > 1 else ""))
        if bits:
            raise HTTPException(409,
                "This still has " + " and ".join(bits) + ". Move or remove "
                "them first, or it disappears from the list while the chart "
                "keeps showing it.")

    if body.get("parent_id") == unit_id:
        raise HTTPException(400, "A unit cannot report to itself.")
    # A cycle would make the tree undrawable and the escalation chain infinite.
    if body.get("parent_id"):
        cyclic = pg.execute(text("""
            WITH RECURSIVE up AS (
                SELECT org_unit_id, parent_id FROM org_unit WHERE org_unit_id = :new
                UNION ALL
                SELECT u.org_unit_id, u.parent_id FROM org_unit u JOIN up ON u.org_unit_id = up.parent_id
            ) SELECT 1 FROM up WHERE org_unit_id = :me
        """), {"new": body["parent_id"], "me": unit_id}).first()
        if cyclic:
            raise HTTPException(400, "That would make the unit report to itself, "
                                     "through one of the units under it.")

    unit_type = (body.get("unit_type") or "").upper() or None
    if unit_type and unit_type not in UNIT_TYPES:
        raise HTTPException(400, f"unit_type must be one of {', '.join(UNIT_TYPES)}.")

    pg.execute(text("""
        UPDATE org_unit
           SET name      = COALESCE(NULLIF(:n, ''), name),
               code      = COALESCE(NULLIF(:c, ''), code),
               scope     = COALESCE(NULLIF(:sc, ''), scope),
               parent_id = CASE WHEN :set_parent THEN :p ELSE parent_id END,
               unit_type = COALESCE(:t, unit_type),
               plant_id  = CASE WHEN :set_plant THEN :pl ELSE plant_id END,
               purpose   = CASE WHEN :set_purpose THEN NULLIF(:pu, '') ELSE purpose END,
               sort_order = COALESCE(:so, sort_order),
               status    = COALESCE(NULLIF(:st, ''), status),
               updated_at = now()
         WHERE org_unit_id = :id
    """), {"id": unit_id, "n": (body.get("name") or "").strip(),
           "c": code, "sc": scope,
           "set_parent": "parent_id" in body, "p": body.get("parent_id"),
           "t": unit_type, "set_plant": "plant_id" in body, "pl": body.get("plant_id"),
           "set_purpose": "purpose" in body, "pu": (body.get("purpose") or "").strip(),
           "so": body.get("sort_order"), "st": (body.get("status") or "").strip().upper()})
    pg.commit()
    return {"ok": True}


@router.delete("/units/{unit_id}")
def delete_unit(unit_id: int, request: Request,
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Delete a department nothing refers to. Anything else is retired.

    Nine tables point at org_unit — posts, sub-departments, accountabilities,
    SAP labels, assets, operators, employment history, HOTO templates and the
    scope on a user's access. Deleting a row they reference either breaks the
    reference or silently drops somebody's asset register, so this refuses and
    says what is in the way.

    In practice that means almost nothing is deletable: every one of the 35
    departments carries at least a SAP label. That is the honest answer rather
    than a defect — a department that has ever been used is history, and
    retiring it is what removes it from the screens while leaving the history
    attached to it.
    """
    _require(db, request, MANAGE)

    row = pg.execute(text(
        "SELECT u.name, u.code, u.status, "
        "  (SELECT count(*) FROM org_post p WHERE p.org_unit_id=u.org_unit_id) AS posts, "
        "  (SELECT count(*) FROM org_unit c WHERE c.parent_id=u.org_unit_id) AS children, "
        "  (SELECT count(*) FROM org_accountability a WHERE a.org_unit_id=u.org_unit_id) AS answers, "
        "  (SELECT count(*) FROM org_unit_source x WHERE x.org_unit_id=u.org_unit_id) AS labels, "
        "  (SELECT count(*) FROM asset a WHERE a.org_unit_id=u.org_unit_id) AS assets, "
        "  (SELECT count(*) FROM operator o WHERE o.org_unit_id=u.org_unit_id) AS operators, "
        "  (SELECT count(*) FROM party_employment e WHERE e.org_unit_id=u.org_unit_id) AS employments, "
        "  (SELECT count(*) FROM hoto_checklist_template h WHERE h.org_unit_id=u.org_unit_id) AS hoto, "
        "  (SELECT count(*) FROM user_access w WHERE w.scope_org_unit_id=u.org_unit_id) AS access "
        "FROM org_unit u WHERE u.org_unit_id = :id"
    ), {"id": unit_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such department.")

    named = [
        ("posts", "post"), ("children", "sub-department"),
        ("answers", "thing it answers for"), ("labels", "SAP label"),
        ("assets", "asset"), ("operators", "operator"),
        ("employments", "employment record"), ("hoto", "HOTO template"),
        ("access", "user access rule"),
    ]
    holding = [(row[k], word) for k, word in named if row[k]]
    if holding:
        bits = [f"{n} {word}" + ("s" if n > 1 else "") for n, word in holding]
        raise HTTPException(409,
            row["name"] + " still has " + ", ".join(bits) + ". Retire it "
            "instead — that takes it off the screens and leaves all of this "
            "attached to it.")

    pg.execute(text("DELETE FROM org_unit WHERE org_unit_id = :id"), {"id": unit_id})
    pg.commit()
    return {"ok": True, "name": row["name"]}


@router.post("/units/{unit_id}/labels")
def add_label(unit_id: int, request: Request, body: dict = Body(...),
              db: Session = Depends(get_db),
              pg: Session = Depends(get_minehub_db)) -> dict:
    """Tell the platform that an outside system calls this unit something else."""
    _require(db, request, MANAGE)

    system = (body.get("system") or "SAP_DEPT").upper()
    label = (body.get("external_label") or "").strip()
    if not label:
        raise HTTPException(400, "A label is needed.")

    taken = pg.execute(text("""SELECT u.name FROM org_unit_source s
                                 JOIN org_unit u ON u.org_unit_id = s.org_unit_id
                                WHERE s.system = :s AND s.external_label = :l"""),
                       {"s": system, "l": label}).scalar()
    if taken:
        raise HTTPException(409, f"'{label}' already points at {taken}.")

    pg.execute(text("""INSERT INTO org_unit_source (org_unit_id, system, external_label,
                                                    note, created_by)
                       VALUES (:u, :s, :l, NULLIF(:n, ''), :by)"""),
               {"u": unit_id, "s": system, "l": label,
                "n": (body.get("note") or "").strip(), "by": _actor(request)})
    pg.commit()
    return {"ok": True}


@router.delete("/labels/{label_id}")
def drop_label(label_id: int, request: Request,
               db: Session = Depends(get_db),
               pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, MANAGE)
    pg.execute(text("DELETE FROM org_unit_source WHERE org_unit_source_id = :id"),
               {"id": label_id})
    pg.commit()
    return {"ok": True}


# ── The title list ────────────────────────────────────────────────────────
# Titles were free text: 132 distinct ones across 134 posts, which is not a
# vocabulary. These endpoints are what makes the list a list — searchable
# when you fill a post, and maintainable in one place rather than 134.

def _title_for(pg: Session, body: dict, actor: str) -> int | None:
    """The title id a post should carry, from whatever the caller sent.

    Takes title_id if given, otherwise finds or creates the entry for the
    text. Creating on the way through is deliberate: a new job should not
    need two trips, and a title typed twice in two posts has to land on one
    entry or the list is back to being free text with extra steps.
    """
    if body.get("title_id"):
        tid = int(body["title_id"])
        if not pg.execute(text("""SELECT 1 FROM org_post_title
                                   WHERE title_id = :t"""), {"t": tid}).first():
            raise HTTPException(400, "That title is not in the list.")
        return tid

    text_in = (body.get("title") or "").strip()
    if not text_in:
        return None
    found = pg.execute(text("""SELECT title_id FROM org_post_title
                                WHERE lower(btrim(title)) = lower(btrim(:t))"""),
                       {"t": text_in}).scalar()
    if found:
        return int(found)
    return int(pg.execute(text("""
        INSERT INTO org_post_title (title, remarks, created_by)
        VALUES (btrim(:t), 'Added while filling a post.', :by)
        RETURNING title_id"""), {"t": text_in, "by": actor}).scalar())


@router.get("/titles")
def list_titles(request: Request, q: str | None = Query(None),
                include_retired: bool = Query(False),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """The title list, with how many posts use each one.

    The count is the whole reason this screen is worth having: it is what
    tells you a title is a typo nobody else uses, or a real job on nine
    posts that must not be renamed carelessly.
    """
    _require(db, request, VIEW)
    rows = [dict(r) for r in pg.execute(text("""
        SELECT t.title_id, t.title, t.status, t.remarks, t.created_by,
               t.created_at::date AS created_on,
               count(p.post_id) FILTER (WHERE p.status = 'ACTIVE') AS posts,
               count(p.post_id) FILTER (WHERE p.status <> 'ACTIVE') AS retired_posts,
               count(h.holding_id) FILTER (WHERE h.valid_to IS NULL) AS people
          FROM org_post_title t
          LEFT JOIN org_post p ON p.title_id = t.title_id
          LEFT JOIN org_post_holding h ON h.post_id = p.post_id
                AND p.status = 'ACTIVE'
         WHERE (:all OR t.status = 'ACTIVE')
           AND (:q = '' OR t.title ILIKE '%' || :q || '%')
         GROUP BY t.title_id
         ORDER BY count(p.post_id) FILTER (WHERE p.status = 'ACTIVE') DESC, t.title
    """), {"all": include_retired, "q": (q or "").strip()}).mappings()]
    return {
        "titles": rows,
        "summary": {
            "titles": len(rows),
            "unused": sum(1 for r in rows if r["posts"] == 0),
            "retired": sum(1 for r in rows if r["status"] == "RETIRED"),
        },
    }


@router.post("/titles")
def create_title(request: Request, body: dict = Body(...),
                 db: Session = Depends(get_db),
                 pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, MANAGE)
    title = (body.get("title") or "").strip()
    if not title:
        raise HTTPException(400, "A title needs some text.")
    clash = pg.execute(text("""SELECT title FROM org_post_title
                                WHERE lower(btrim(title)) = lower(btrim(:t))"""),
                       {"t": title}).scalar()
    if clash:
        raise HTTPException(409, f"The list already has {clash}.")
    tid = pg.execute(text("""
        INSERT INTO org_post_title (title, remarks, created_by)
        VALUES (btrim(:t), NULLIF(btrim(:r), ''), :by)
        RETURNING title_id"""),
        {"t": title, "r": body.get("remarks") or "",
         "by": _actor(request)}).scalar()
    pg.commit()
    return {"title_id": tid, "title": title}


@router.patch("/titles/{title_id}")
def update_title(title_id: int, request: Request, body: dict = Body(...),
                 db: Session = Depends(get_db),
                 pg: Session = Depends(get_minehub_db)) -> dict:
    """Rename or retire. A rename reaches every post holding it, by trigger.

    Retiring is not deleting: it takes the title out of the picker and leaves
    the posts carrying it alone. A job we no longer recruit for is still
    somebody's job, and blanking their card to tidy a list is not a trade
    worth making.
    """
    _require(db, request, MANAGE)
    row = pg.execute(text("""SELECT title, status FROM org_post_title
                              WHERE title_id = :t"""),
                     {"t": title_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such title.")

    title = (body.get("title") or "").strip()
    if title and title.lower() != (row["title"] or "").lower():
        clash = pg.execute(text("""SELECT title FROM org_post_title
                                    WHERE lower(btrim(title)) = lower(btrim(:t))
                                      AND title_id <> :id"""),
                           {"t": title, "id": title_id}).scalar()
        if clash:
            raise HTTPException(409, f"The list already has {clash}.")

    status = (body.get("status") or "").strip().upper()
    if status and status not in ("ACTIVE", "RETIRED"):
        raise HTTPException(400, "status is ACTIVE or RETIRED.")

    pg.execute(text("""
        UPDATE org_post_title
           SET title   = COALESCE(NULLIF(btrim(:t), ''), title),
               status  = COALESCE(NULLIF(:s, ''), status),
               remarks = CASE WHEN :set_r THEN NULLIF(btrim(:r), '') ELSE remarks END,
               updated_at = now()
         WHERE title_id = :id"""),
        {"id": title_id, "t": title, "s": status,
         "set_r": "remarks" in body, "r": body.get("remarks") or ""})
    moved = pg.execute(text("""SELECT count(*) FROM org_post
                                WHERE title_id = :t AND status = 'ACTIVE'"""),
                       {"t": title_id}).scalar()
    pg.commit()
    return {"ok": True, "posts_moved": int(moved or 0) if title else 0}


@router.delete("/titles/{title_id}")
def delete_title(title_id: int, request: Request,
                 db: Session = Depends(get_db),
                 pg: Session = Depends(get_minehub_db)) -> dict:
    """Delete a title nothing uses. Anything in use is retired instead.

    Refusing rather than cascading: deleting a title that posts point at
    would either blank their names or break the reference, and neither is
    something a tidy-up should be able to do by accident.
    """
    _require(db, request, MANAGE)
    row = pg.execute(text("""
        SELECT t.title,
               count(p.post_id) FILTER (WHERE p.status = 'ACTIVE') AS live,
               count(p.post_id) AS any_post
          FROM org_post_title t
          LEFT JOIN org_post p ON p.title_id = t.title_id
         WHERE t.title_id = :t GROUP BY t.title"""),
        {"t": title_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such title.")
    if row["any_post"]:
        raise HTTPException(409,
            f"{row['live']} posts use {row['title']}. Retire it instead — "
            "that takes it out of the picker and leaves those posts alone.")
    pg.execute(text("DELETE FROM org_post_title WHERE title_id = :t"), {"t": title_id})
    pg.commit()
    return {"ok": True, "title": row["title"]}


@router.post("/posts")
def create_post(request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, MANAGE)

    unit_id = body.get("org_unit_id")
    post_type = (body.get("post_type") or "MEMBER").upper()
    title = (body.get("title") or "").strip()
    if not unit_id:
        raise HTTPException(400, "A post belongs to a unit.")
    if post_type not in POST_TYPES:
        raise HTTPException(400, f"post_type must be one of {', '.join(POST_TYPES)}.")
    if not title:
        raise HTTPException(400, "A post needs a title.")

    # The unique indexes would refuse this anyway; saying so in words is kinder
    # than a constraint name.
    if post_type in ("DEPARTMENT_HEAD", "MATERIAL_CUSTODIAN"):
        clash = pg.execute(text("""SELECT title FROM org_post
                                    WHERE org_unit_id = :u AND post_type = :t
                                      AND status = 'ACTIVE'"""),
                           {"u": unit_id, "t": post_type}).scalar()
        if clash:
            raise HTTPException(409, f"This unit already has one: {clash}. "
                                     "Change who holds it rather than adding a second.")

    post_id = pg.execute(text("""
        INSERT INTO org_post (org_unit_id, title, title_id, post_type,
                              reports_to_post_id, remarks, created_by)
        VALUES (:u, :t, :tid, :ty, :r, NULLIF(:rm, ''), :by)
        RETURNING post_id
    """), {"u": unit_id, "t": title, "tid": _title_for(pg, body, _actor(request)),
           "ty": post_type,
           "r": body.get("reports_to_post_id"),
           "rm": (body.get("remarks") or "").strip(), "by": _actor(request)}).scalar()
    pg.commit()
    return {"post_id": post_id}


def _party_for_emp(pg: Session, emp_id: str, actor: str) -> tuple[int, str]:
    """The party row for an SAP employee code, made on first use.

    The picker offers all 968 people on the payroll and most have no party
    row, while org_post_holding.party_id is NOT NULL — so without this they
    can be found and then not assigned, which is a worse screen than not
    finding them at all.

    Shared by every path that places somebody, because two copies of this
    drift and the second one forgets the identity row, which is how the same
    person ends up with two party ids and a chart that cannot add them up.
    """
    party_id = pg.execute(text("""
        SELECT i.party_id FROM party_identity i
         WHERE i.external_code = :e AND i.system = 'SAP' LIMIT 1
    """), {"e": emp_id}).scalar()

    name = pg.execute(text("""SELECT empname FROM balcorpdb.v_employee_master
                               WHERE empid::text = :e AND status <> 'Withdrawn'"""),
                      {"e": emp_id}).scalar()
    if not name and not party_id:
        raise HTTPException(400, "That employee is not on the payroll master.")

    if not party_id:
        party_id = pg.execute(text("""
            INSERT INTO party (party_type, legal_name, status, created_by)
            VALUES ('PERSON', :n, 'ACTIVE', :by) RETURNING party_id
        """), {"n": name, "by": actor}).scalar()
        # The SAP code is how everything else finds them again. A party row
        # without it is a duplicate waiting to be made on the next assignment.
        pg.execute(text("""
            INSERT INTO party_identity (party_id, system, external_code, is_primary,
                                        created_by)
            VALUES (:p, 'SAP', :e, true, :by)
            ON CONFLICT DO NOTHING
        """), {"p": party_id, "e": emp_id, "by": actor})

    if not name:
        name = pg.execute(text("SELECT legal_name FROM party WHERE party_id = :p"),
                          {"p": party_id}).scalar()
    return party_id, name


@router.post("/posts/branch")
def add_branch(request: Request, body: dict = Body(...),
               db: Session = Depends(get_db),
               pg: Session = Depends(get_minehub_db)) -> dict:
    """Add a post relative to one already on the chart.

    BELOW hangs the new post off the anchor. ABOVE puts it between the anchor
    and whoever the anchor reports to, and moves the anchor under it — which
    is the only way to add a layer of management without hand-editing two
    rows and getting the order wrong in between.

    ABOVE deliberately moves ONLY the anchor, not its siblings. Promoting
    somebody over a whole peer group is a different act with different
    consequences, and quietly doing it because it was convenient here is how
    an org chart stops matching the organisation.
    """
    _require(db, request, MANAGE)

    anchor_id = body.get("anchor_post_id")
    placement = (body.get("placement") or "BELOW").upper()
    title = (body.get("title") or "").strip()
    post_type = (body.get("post_type") or "MEMBER").upper()

    if placement not in ("ABOVE", "BELOW"):
        raise HTTPException(400, "placement must be ABOVE or BELOW.")
    if not title:
        raise HTTPException(400, "A post needs a title.")
    if post_type not in POST_TYPES:
        raise HTTPException(400, f"post_type must be one of {', '.join(POST_TYPES)}.")

    anchor = pg.execute(text("""SELECT post_id, org_unit_id, reports_to_post_id, title
                                  FROM org_post WHERE post_id = :id AND status = 'ACTIVE'"""),
                        {"id": anchor_id}).mappings().first()
    if not anchor:
        raise HTTPException(404, "That post is not on the chart.")

    # Default to the anchor's own unit: a post added from a department's chart
    # almost always belongs to that department, and asking every time is noise.
    unit_id = body.get("org_unit_id") or anchor["org_unit_id"]

    if post_type in ("DEPARTMENT_HEAD", "MATERIAL_CUSTODIAN"):
        clash = pg.execute(text("""SELECT title FROM org_post
                                    WHERE org_unit_id = :u AND post_type = :t
                                      AND status = 'ACTIVE'"""),
                           {"u": unit_id, "t": post_type}).scalar()
        if clash:
            raise HTTPException(409, f"This unit already has one: {clash}. "
                                     "Change who holds it rather than adding a second.")

    parent = anchor["post_id"] if placement == "BELOW" else anchor["reports_to_post_id"]

    post_id = pg.execute(text("""
        INSERT INTO org_post (org_unit_id, title, title_id, post_type,
                              reports_to_post_id, remarks, created_by)
        VALUES (:u, :t, :tid, :ty, :r, NULLIF(:rm, ''), :by)
        RETURNING post_id
    """), {"u": unit_id, "t": title, "tid": _title_for(pg, body, _actor(request)),
           "ty": post_type, "r": parent,
           "rm": (body.get("remarks") or "").strip(), "by": _actor(request)}).scalar()

    if placement == "ABOVE":
        pg.execute(text("""UPDATE org_post SET reports_to_post_id = :new, updated_at = now()
                            WHERE post_id = :anchor"""),
                   {"new": post_id, "anchor": anchor["post_id"]})

    # Optionally fill it on the way. Adding a post and then hunting for it in
    # another screen to put somebody in it is two jobs for one decision.
    placed, moved_from = None, []
    emp_id = (body.get("emp_id") or "").strip()
    if emp_id:
        party_id, name = _party_for_emp(pg, emp_id, _actor(request))
        for old in (body.get("move_from_post_ids") or []):
            closed = pg.execute(text("""
                UPDATE org_post_holding h SET valid_to = CURRENT_DATE,
                       remarks = concat_ws(' ', h.remarks,
                           'Closed on ' || CURRENT_DATE || ': moved to another post.')
                  FROM org_post p
                 WHERE h.post_id = p.post_id AND h.post_id = :old
                   AND h.emp_id = :e AND h.valid_to IS NULL
                RETURNING p.title"""), {"old": old, "e": emp_id}).scalar()
            if closed:
                moved_from.append(closed)

        pg.execute(text("""
            INSERT INTO org_post_holding (post_id, party_id, emp_id, basis, source,
                                          valid_from, created_by, remarks)
            VALUES (:p, :pa, :e, 'SUBSTANTIVE', 'DECLARED', CURRENT_DATE, :by,
                    NULLIF(:rm, ''))
        """), {"p": post_id, "pa": party_id, "e": emp_id, "by": _actor(request),
               "rm": (body.get("holder_remarks") or "").strip()})
        placed = name

    pg.commit()
    return {"post_id": post_id, "placement": placement,
            "reports_to_post_id": parent, "placed": placed,
            "moved_from": moved_from}


@router.patch("/posts/{post_id}")
def update_post(post_id: int, request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, MANAGE)

    if body.get("reports_to_post_id") == post_id:
        raise HTTPException(400, "A post cannot report to itself.")
    if body.get("functional_reports_to_post_id") == post_id:
        raise HTTPException(400, "A post cannot answer to itself.")

    post_type = (body.get("post_type") or "").strip().upper()
    if post_type and post_type not in POST_TYPES:
        raise HTTPException(400, f"post_type must be one of {', '.join(POST_TYPES)}.")
    if post_type in ("DEPARTMENT_HEAD", "MATERIAL_CUSTODIAN"):
        # The unique index would refuse it; the constraint name would not tell
        # anybody which post is already in the way.
        clash = pg.execute(text("""SELECT p.title FROM org_post p
                                    WHERE p.org_unit_id = (SELECT org_unit_id FROM org_post
                                                            WHERE post_id = :id)
                                      AND p.post_type = :t AND p.status = 'ACTIVE'
                                      AND p.post_id <> :id"""),
                           {"id": post_id, "t": post_type}).scalar()
        if clash:
            raise HTTPException(409, f"This department already has one: {clash}.")

    # Walking up the solid line from the proposed parent: if we meet this post
    # on the way, the move would cut a branch loose from the root and the
    # chart would simply stop drawing it, with nothing to say why.
    if body.get("reports_to_post_id"):
        loops = pg.execute(text("""
            WITH RECURSIVE up AS (
                SELECT post_id, reports_to_post_id FROM org_post WHERE post_id = :new
                UNION ALL
                SELECT p.post_id, p.reports_to_post_id FROM org_post p
                  JOIN up ON p.post_id = up.reports_to_post_id)
            SELECT 1 FROM up WHERE post_id = :me LIMIT 1
        """), {"new": body["reports_to_post_id"], "me": post_id}).scalar()
        if loops:
            raise HTTPException(400, "That would make the post report to somebody "
                                     "who already reports to it.")

    pg.execute(text("""
        UPDATE org_post
           SET title = COALESCE(NULLIF(:t, ''), title),
               title_id = COALESCE(:tid, title_id),
               post_type = COALESCE(NULLIF(:pt, ''), post_type),
               reports_to_post_id = CASE WHEN :set_rep THEN :r ELSE reports_to_post_id END,
               functional_reports_to_post_id = CASE WHEN :set_fn THEN :fn
                                                    ELSE functional_reports_to_post_id END,
               remarks = CASE WHEN :set_rm THEN NULLIF(:rm, '') ELSE remarks END,
               status = COALESCE(NULLIF(:st, ''), status)
         WHERE post_id = :id
    """), {"id": post_id, "t": (body.get("title") or "").strip(),
           "tid": _title_for(pg, body, _actor(request)),
           "pt": post_type,
           "set_rep": "reports_to_post_id" in body, "r": body.get("reports_to_post_id"),
           "set_fn": "functional_reports_to_post_id" in body,
           "fn": body.get("functional_reports_to_post_id"),
           "set_rm": "remarks" in body, "rm": (body.get("remarks") or "").strip(),
           "st": (body.get("status") or "").strip().upper()})
    pg.commit()
    return {"ok": True}


@router.delete("/posts/{post_id}")
def remove_post(post_id: int, request: Request,
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Take a post off the chart.

    Retired, not erased: status goes INACTIVE and the row stays. A post that
    existed is part of how the organisation looked, and the holdings that
    point at it are somebody's record of a job they did. Deleting the row
    would take those with it.

    Its reports are handed to its own manager rather than cut loose. A post
    whose parent vanishes stops being drawn at all — the tree walk simply
    never reaches it — so the branch would disappear from the chart with
    nothing anywhere to say why.

    Refused while somebody is in it. Moving a person out is a decision about
    that person, and doing it silently as a side effect of tidying the chart
    is how somebody ends up with no post and no record of losing one.
    """
    _require(db, request, MANAGE)

    post = pg.execute(text("""SELECT p.post_id, p.title, p.reports_to_post_id, p.is_body,
                                     u.name AS unit
                                FROM org_post p
                                JOIN org_unit u ON u.org_unit_id = p.org_unit_id
                               WHERE p.post_id = :id AND p.status = 'ACTIVE'"""),
                      {"id": post_id}).mappings().first()
    if not post:
        raise HTTPException(404, "That post is not on the chart.")

    holder = pg.execute(text("""SELECT COALESCE(v.empname, pa.legal_name) AS who
                                  FROM org_post_holding h
                                  LEFT JOIN party pa ON pa.party_id = h.party_id
                                  LEFT JOIN balcorpdb.v_employee_master v
                                         ON v.empid::text = h.emp_id
                                 WHERE h.post_id = :id AND h.valid_to IS NULL
                                 LIMIT 1"""), {"id": post_id}).scalar()
    if holder:
        raise HTTPException(409, f"{holder} is in this post. Move them to another "
                                 "post first, then remove this one.")

    if post["reports_to_post_id"] is None:
        raise HTTPException(409, "This is the top of the chart. Everything else "
                                 "hangs off it, so it cannot be removed.")

    moved = [dict(r) for r in pg.execute(text(
        """SELECT post_id, title FROM org_post
            WHERE reports_to_post_id = :id AND status = 'ACTIVE'"""),
        {"id": post_id}).mappings()]

    pg.execute(text("""UPDATE org_post SET reports_to_post_id = :up, updated_at = now()
                        WHERE reports_to_post_id = :id AND status = 'ACTIVE'"""),
               {"up": post["reports_to_post_id"], "id": post_id})

    # A dotted line to a post nobody can see is a line to nowhere.
    pg.execute(text("""UPDATE org_post SET functional_reports_to_post_id = NULL,
                                           updated_at = now()
                        WHERE functional_reports_to_post_id = :id"""), {"id": post_id})

    pg.execute(text("""UPDATE org_post_vacancy
                          SET status = 'DROPPED', closed_on = CURRENT_DATE,
                              closed_note = 'The post was removed from the chart.',
                              updated_at = now()
                        WHERE post_id = :id AND status NOT IN ('FILLED', 'DROPPED')"""),
               {"id": post_id})

    pg.execute(text("""UPDATE org_post
                          SET status = 'INACTIVE', updated_at = now(),
                              remarks = concat_ws(' ', remarks,
                                  'Removed from the chart on ' || CURRENT_DATE || '.')
                        WHERE post_id = :id"""), {"id": post_id})
    pg.commit()

    return {"ok": True, "title": post["title"],
            "moved_up": [m["title"] for m in moved]}


@router.post("/posts/{post_id}/holder")
def set_holder(post_id: int, request: Request, body: dict = Body(...),
               db: Session = Depends(get_db),
               pg: Session = Depends(get_minehub_db)) -> dict:
    """Put somebody in a post.

    The person who was there is dated out on the day the new one starts, not
    deleted. Acting and additional charge sit alongside the substantive holder
    rather than displacing them, which is what those words mean on site.
    """
    _require(db, request, MANAGE)

    party_id = body.get("party_id")
    emp_id_in = (body.get("emp_id") or "").strip()

    # The picker now offers all 968 people on the payroll, and most of them
    # have no party row — party_id is NOT NULL, so without this they could be
    # found and then not assigned, which is a worse screen than not finding
    # them. Make the row on first use from the master's own name.
    if not party_id and emp_id_in:
        party_id, _ = _party_for_emp(pg, emp_id_in, _actor(request))

    if not party_id:
        raise HTTPException(400, "Choose a person.")
    basis = (body.get("basis") or "SUBSTANTIVE").upper()
    if basis not in ("SUBSTANTIVE", "ACTING", "ADDITIONAL"):
        raise HTTPException(400, "basis must be SUBSTANTIVE, ACTING or ADDITIONAL.")
    start = body.get("valid_from") or date.today().isoformat()
    actor = _actor(request)

    emp_id = emp_id_in or pg.execute(text("""SELECT external_code FROM party_identity
                                 WHERE party_id = :p AND system = 'SAP'
                                 ORDER BY is_primary DESC LIMIT 1"""),
                        {"p": party_id}).scalar()

    if basis == "SUBSTANTIVE":
        # Close whoever is there — including an unconfirmed proposal, which is
        # exactly what "somebody has now decided" should do to a guess.
        pg.execute(text("""
            UPDATE org_post_holding
               SET valid_to = GREATEST(valid_from, CAST(:start AS date) - 1)
             WHERE post_id = :id AND valid_to IS NULL AND basis = 'SUBSTANTIVE'
        """), {"id": post_id, "start": start})

    holding_id = pg.execute(text("""
        INSERT INTO org_post_holding (post_id, party_id, emp_id, basis, valid_from,
                                      source, confirmed_by, confirmed_at, remarks, created_by)
        VALUES (:id, :p, :e, :b, CAST(:start AS date), 'DECLARED', :by, now(),
                NULLIF(:rm, ''), :by)
        RETURNING holding_id
    """), {"id": post_id, "p": party_id, "e": emp_id, "b": basis, "start": start,
           "by": actor, "rm": (body.get("remarks") or "").strip()}).scalar()
    pg.commit()
    return {"holding_id": holding_id}


@router.post("/holdings/{holding_id}/confirm")
def confirm_holding(holding_id: int, request: Request,
                    db: Session = Depends(get_db),
                    pg: Session = Depends(get_minehub_db)) -> dict:
    """Agree with a proposal the import made. Until this, it is a suggestion."""
    _require(db, request, MANAGE)

    row = pg.execute(text("SELECT confirmed_at FROM org_post_holding WHERE holding_id = :id"),
                     {"id": holding_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such holding.")
    if row["confirmed_at"]:
        return {"ok": True, "already": True}

    pg.execute(text("""UPDATE org_post_holding
                          SET source = 'DECLARED', confirmed_by = :by, confirmed_at = now()
                        WHERE holding_id = :id"""),
               {"id": holding_id, "by": _actor(request)})
    pg.commit()
    return {"ok": True}


@router.delete("/holdings/{holding_id}")
def end_holding(holding_id: int, request: Request,
                on: str | None = Query(None, description="Last day held. Today if omitted."),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """End a holding. The row stays — a post with nobody in it is a fact worth
    keeping, and so is who was in it before."""
    _require(db, request, MANAGE)

    pg.execute(text("""UPDATE org_post_holding
                          SET valid_to = GREATEST(valid_from, COALESCE(CAST(:on AS date), CURRENT_DATE))
                        WHERE holding_id = :id AND valid_to IS NULL"""),
               {"id": holding_id, "on": on})
    pg.commit()
    return {"ok": True}


@router.post("/accountability")
def add_accountability(request: Request, body: dict = Body(...),
                       db: Session = Depends(get_db),
                       pg: Session = Depends(get_minehub_db)) -> dict:
    """Record what a unit answers for, and where the source system keeps it."""
    _require(db, request, MANAGE)

    domain = (body.get("domain") or "").upper()
    if domain not in DOMAINS:
        raise HTTPException(400, f"domain must be one of {', '.join(DOMAINS)}.")
    if not body.get("org_unit_id"):
        raise HTTPException(400, "An accountability belongs to a unit.")

    new_id = pg.execute(text("""
        INSERT INTO org_accountability (org_unit_id, domain, post_id, scope_system,
                                        scope_ref, description, created_by)
        VALUES (:u, :d, :p, NULLIF(:ss, ''), NULLIF(:sr, ''), NULLIF(:de, ''), :by)
        RETURNING accountability_id
    """), {"u": body["org_unit_id"], "d": domain, "p": body.get("post_id"),
           "ss": (body.get("scope_system") or "").strip().upper(),
           "sr": (body.get("scope_ref") or "").strip(),
           "de": (body.get("description") or "").strip(), "by": _actor(request)}).scalar()
    pg.commit()
    return {"accountability_id": new_id}


@router.patch("/accountability/{acc_id}")
def update_accountability(acc_id: int, request: Request, body: dict = Body(...),
                          db: Session = Depends(get_db),
                          pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, MANAGE)
    pg.execute(text("""
        UPDATE org_accountability
           SET scope_system = CASE WHEN :set_ss THEN NULLIF(:ss, '') ELSE scope_system END,
               scope_ref    = CASE WHEN :set_sr THEN NULLIF(:sr, '') ELSE scope_ref END,
               description  = CASE WHEN :set_de THEN NULLIF(:de, '') ELSE description END,
               post_id      = CASE WHEN :set_po THEN :po ELSE post_id END,
               status       = COALESCE(NULLIF(:st, ''), status)
         WHERE accountability_id = :id
    """), {"id": acc_id,
           "set_ss": "scope_system" in body, "ss": (body.get("scope_system") or "").strip().upper(),
           "set_sr": "scope_ref" in body, "sr": (body.get("scope_ref") or "").strip(),
           "set_de": "description" in body, "de": (body.get("description") or "").strip(),
           "set_po": "post_id" in body, "po": body.get("post_id"),
           "st": (body.get("status") or "").strip().upper()})
    pg.commit()
    return {"ok": True}


@router.get("/me")
def me(request: Request,
       pg: Session = Depends(get_minehub_db)) -> dict:
    """Where the signed-in person sits, and what they are accountable for.

    This is the call the inventory portal will make on every page: it needs to
    know whose department's material to show, and whether this person is the
    one an escalation stops at.
    """
    emp_id = _actor(request)

    where = pg.execute(text("""
        SELECT u.org_unit_id, u.name AS unit, u.code, e.designation
          FROM party_identity i
          JOIN party_employment e ON e.party_id = i.party_id AND e.valid_to IS NULL
          JOIN org_unit u ON u.org_unit_id = e.org_unit_id
         WHERE i.system = 'SAP' AND i.external_code = :emp
         ORDER BY e.valid_from DESC LIMIT 1
    """), {"emp": emp_id}).mappings().first()

    holds = [dict(r) for r in pg.execute(text("""
        SELECT p.post_id, p.title, p.post_type, u.org_unit_id, u.name AS unit,
               h.basis, h.valid_from, h.confirmed_at IS NOT NULL AS confirmed
          FROM org_post_holding h
          JOIN org_post p ON p.post_id = h.post_id
          JOIN org_unit u ON u.org_unit_id = p.org_unit_id
         WHERE h.emp_id = :emp AND h.valid_to IS NULL
         ORDER BY p.post_type, u.name
    """), {"emp": emp_id}).mappings()]

    return {
        "emp_id": emp_id,
        "unit": dict(where) if where else None,
        "posts": holds,
        "is_department_head": any(h["post_type"] in ("DEPARTMENT_HEAD", "SITE_HEAD")
                                  and h["confirmed"] for h in holds),
    }
