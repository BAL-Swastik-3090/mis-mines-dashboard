"""Access administration — users, roles and permissions.

Roles are data. Creating one is a row, not a deployment, so access policy can
change at the speed the organisation actually changes it.

Two rules protect the bootstrap path and are enforced here rather than trusted
to the UI:

  * You cannot grant a permission you do not hold. Otherwise an Access Manager
    could mint a role carrying platform settings and assign it to themselves,
    which is privilege escalation with extra steps.
  * System roles cannot be renamed or deleted. Deleting the role that grants
    access management would leave nobody able to restore it.
"""
from __future__ import annotations

import json
import re
import time

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.database import get_db
from app.minehub_db import get_minehub_db
from app.services import access as access_svc
from app.services.auth import EMP_TBL, _auth_db

router = APIRouter(prefix="/api/access", tags=["Access"])


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


# Employee names come from the HR master on the remote MySQL, cost a round trip,
# and change about never. Cached so the user list does not pay for them on every
# open.
_NAME_TTL = 600.0
_name_cache: dict[str, tuple[dict[str, dict], float]] = {}


def _employee_details(db, emp_ids: list[str]) -> dict[str, dict]:
    if not emp_ids:
        return {}
    key = ",".join(sorted(emp_ids))
    hit = _name_cache.get(key)
    if hit and (time.monotonic() - hit[1]) < _NAME_TTL:
        return hit[0]
    # EMP_TBL is balcorpdb.v_employee_master -- in POSTGRES. It is no longer a
    # table in the MySQL session this function is handed, which is what broke
    # Access Control: every /api/access/users returned 503 and the page showed
    # "Database error" with nobody listed.
    #
    # Columns are aliased because the view names them `department` and
    # `designation`, and because Postgres folds an unquoted EMPID to `empid`,
    # so r["EMPID"] would raise even once the session is right.
    stmt = text(
        f"""SELECT empid AS empid, empname AS empname,
                   department AS empdept, designation AS empdesg
            FROM {EMP_TBL} WHERE empid IN :ids"""
    ).bindparams(bindparam("ids", expanding=True))
    with _auth_db() as s_:
        rows = s_.execute(stmt, {"ids": emp_ids}).mappings().all()
    out = {r["empid"]: {"name": r["empname"], "department": r["empdept"],
                        "designation": r["empdesg"]} for r in rows}
    _name_cache.clear()          # one entry is enough; the key is the id set
    _name_cache[key] = (out, time.monotonic())
    return out


def _describe_permission_change(before: list[str], after: list[str]) -> str:
    """A readable summary, so the trail can be understood without reading JSON."""
    added = [c for c in after if c not in before]
    removed = [c for c in before if c not in after]
    parts = []
    if added:
        parts.append(f"added {', '.join(added)}")
    if removed:
        parts.append(f"removed {', '.join(removed)}")
    return "; ".join(parts) or "no change"


def _audit(pg, request: Request, action: str, *, subject_emp_id: str | None = None,
           role_id: int | None = None, role_name: str | None = None,
           before: dict | None = None, after: dict | None = None,
           detail: str | None = None) -> None:
    """Record an access change. Called inside the caller's transaction, so the
    trail and the change commit together — an audited action that did not happen,
    or a change with no trail, would both be worse than either alone."""
    pg.execute(text("""
        INSERT INTO access_audit (actor_emp_id, action, subject_emp_id, role_id, role_name,
                                  before_state, after_state, detail, ip_address)
        VALUES (:actor, :action, :subj, :rid, :rname,
                CAST(:before AS jsonb), CAST(:after AS jsonb), :detail, :ip)
    """), {
        "actor": _actor(request), "action": action, "subj": subject_emp_id,
        "rid": role_id, "rname": role_name,
        "before": json.dumps(before) if before is not None else None,
        "after": json.dumps(after) if after is not None else None,
        "detail": detail,
        "ip": (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or None,
    })


def _require(db, request: Request, code: str) -> None:
    if not access_svc.has_permission(db, _actor(request), code):
        raise HTTPException(403, f"This needs the '{code}' permission.")


# ------------------------------------------------------------------ catalogue
def _all_permissions(pg) -> list[dict]:
    """Every permission in the catalogue. See the note on _roles_visible_to."""
    rows = pg.execute(text("""
        SELECT permission_id, code, module, name, description, is_sensitive, sort_order
        FROM permission ORDER BY sort_order, code
    """)).mappings().all()
    return [dict(r) for r in rows]


@router.get("/permissions")
def list_permissions(request: Request,
                     db: Session = Depends(get_db),
                     pg: Session = Depends(get_minehub_db)) -> list[dict]:
    _require(db, request, "access.users.view")
    return _all_permissions(pg)


# ---------------------------------------------------------------------- roles
def _roles_visible_to(db, pg, actor: str) -> list[dict]:
    """The roles this person may work with.

    A role carrying the standing everything-grant is not listed for anybody
    but a superadmin. An admin who can see it cannot grant it — the checks
    below refuse that — but offering a row that always refuses is a worse
    answer than not offering it, and the mine asked that the role not be
    visible at all.

    A PLAIN FUNCTION, NOT THE ENDPOINT. /catalogue needs the same rows and
    used to get them by calling the endpoint directly, which is how this
    screen broke twice: an endpoint's parameters are a dependency-injection
    contract, and calling one by hand binds whatever is passed, positionally,
    with no check. A Postgres session landed in the `request` slot and the
    Roles tab answered 500 for everybody. The note telling the next person to
    "keep these in step" did not survive the next change, so the shared work
    now lives somewhere that takes exactly what it needs and nothing
    injectable.
    """
    everything = access_svc.is_superadmin(db, actor)
    rows = pg.execute(text("""
        SELECT r.role_id, r.code, r.name, r.description, r.is_system, r.status,
               r.grants_everything,
               -- Migration 139. Presentational only: a grouped role is an
               -- ordinary role carrying ordinary permissions, and every check
               -- in this file treats it as one. The group is what lets both
               -- access screens draw nine entry roles as a single choice with
               -- a picker behind it, instead of nine chips and nine cards.
               r.group_code,
               g.name        AS group_name,
               g.description AS group_description,
               g.sort_order  AS group_sort_order,
               (SELECT count(*) FROM user_access ua
                 WHERE ua.role_id = r.role_id AND ua.valid_to IS NULL) AS user_count,
               COALESCE((SELECT array_agg(p.code ORDER BY p.sort_order)
                           FROM role_permission rp
                           JOIN permission p ON p.permission_id = rp.permission_id
                          WHERE rp.role_id = r.role_id), ARRAY[]::text[]) AS permissions
        FROM role r
        LEFT JOIN role_group g ON g.group_code = r.group_code
        WHERE :all OR NOT r.grants_everything
        ORDER BY r.is_system DESC, r.name
    """), {"all": everything}).mappings().all()
    return [dict(r) for r in rows]


@router.get("/roles")
def list_roles(request: Request, db: Session = Depends(get_db),
               pg: Session = Depends(get_minehub_db)) -> list[dict]:
    _require(db, request, "access.users.view")
    return _roles_visible_to(db, pg, _actor(request))


@router.post("/roles")
def create_role(request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, "access.roles.manage")

    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "A role name is required.")
    code = (body.get("code") or name).strip().upper().replace(" ", "_")
    code = "".join(ch for ch in code if ch.isalnum() or ch == "_")
    if not code:
        raise HTTPException(400, "The role name must contain letters or numbers.")

    if pg.execute(text("SELECT 1 FROM role WHERE code = :c"), {"c": code}).first():
        raise HTTPException(409, f"A role with the code '{code}' already exists.")

    wanted = [str(c) for c in (body.get("permissions") or [])]
    mine = access_svc.permissions_for(db, _actor(request))
    # Escalation guard: you cannot put a permission into a role that you do not
    # hold yourself, or you could grant yourself anything in two steps.
    over = [c for c in wanted if c not in mine]
    if over:
        raise HTTPException(
            403, f"You cannot give a role permissions you do not hold: {', '.join(over)}")

    role_id = pg.execute(text("""
        INSERT INTO role (code, name, description, is_system, created_by)
        VALUES (:c, :n, :d, false, :by) RETURNING role_id
    """), {"c": code, "n": name, "d": body.get("description") or None,
           "by": _actor(request)}).scalar()

    if wanted:
        pg.execute(text("""
            INSERT INTO role_permission (role_id, permission_id, granted_by)
            SELECT :r, permission_id, :by FROM permission WHERE code = ANY(:codes)
        """), {"r": role_id, "by": _actor(request), "codes": wanted})
    _audit(pg, request, "ROLE_CREATED", role_id=role_id, role_name=name,
           after={"code": code, "name": name, "permissions": wanted},
           detail=f"Created role '{name}' with {len(wanted)} permission(s)")
    pg.commit()
    access_svc.invalidate()
    return {"ok": True, "role_id": role_id, "code": code}


@router.put("/roles/{role_id}")
def update_role(role_id: int, request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, "access.roles.manage")

    row = pg.execute(text("""
        SELECT r.code, r.is_system, r.name, r.grants_everything,
               COALESCE((SELECT array_agg(p.code) FROM role_permission rp
                           JOIN permission p ON p.permission_id = rp.permission_id
                          WHERE rp.role_id = r.role_id), ARRAY[]::text[])
        FROM role r WHERE r.role_id = :r
    """), {"r": role_id}).first()
    if not row:
        raise HTTPException(404, "Role not found.")
    code, is_system, role_name, holds_all, before_perms = row

    if holds_all and not access_svc.is_superadmin(db, _actor(request)):
        raise HTTPException(404, "Role not found.")

    if "name" in body or "description" in body:
        if is_system and "name" in body:
            raise HTTPException(400, "A system role cannot be renamed.")
        pg.execute(text("""
            UPDATE role SET name = COALESCE(:n, name), description = COALESCE(:d, description)
            WHERE role_id = :r
        """), {"n": body.get("name"), "d": body.get("description"), "r": role_id})

    if "permissions" in body:
        if holds_all or code == access_svc.SUPERADMIN:
            raise HTTPException(
                400, f"'{role_name}' holds every permission by definition, "
                     "including ones added later, so its permissions cannot be "
                     "edited. Remove that standing grant first if this role "
                     "should only hold some of them.")
        wanted = [str(c) for c in (body.get("permissions") or [])]
        mine = access_svc.permissions_for(db, _actor(request))
        over = [c for c in wanted if c not in mine]
        if over:
            raise HTTPException(
                403, f"You cannot give a role permissions you do not hold: {', '.join(over)}")

        pg.execute(text("DELETE FROM role_permission WHERE role_id = :r"), {"r": role_id})
        if wanted:
            pg.execute(text("""
                INSERT INTO role_permission (role_id, permission_id, granted_by)
                SELECT :r, permission_id, :by FROM permission WHERE code = ANY(:codes)
            """), {"r": role_id, "by": _actor(request), "codes": wanted})

        _audit(pg, request, "ROLE_PERMISSIONS_SET", role_id=role_id, role_name=role_name,
               before={"permissions": sorted(before_perms)},
               after={"permissions": sorted(wanted)},
               detail=_describe_permission_change(sorted(before_perms), sorted(wanted)))

    pg.commit()
    access_svc.invalidate()
    return {"ok": True, "role_id": role_id}


@router.delete("/roles/{role_id}")
def delete_role(role_id: int, request: Request,
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, "access.roles.manage")

    row = pg.execute(text("""
        SELECT r.code, r.is_system,
               (SELECT count(*) FROM user_access ua
                 WHERE ua.role_id = r.role_id AND ua.valid_to IS NULL)
        FROM role r WHERE r.role_id = :r
    """), {"r": role_id}).first()
    if not row:
        raise HTTPException(404, "Role not found.")
    _code, is_system, holders = row

    if is_system:
        raise HTTPException(400, "A system role cannot be deleted.")
    if holders:
        raise HTTPException(
            400, f"{holders} {'person holds' if holders == 1 else 'people hold'} this role. "
                 "Move them to another role first.")

    name = pg.execute(text("SELECT name FROM role WHERE role_id = :r"),
                      {"r": role_id}).scalar()
    pg.execute(text("DELETE FROM role WHERE role_id = :r"), {"r": role_id})
    _audit(pg, request, "ROLE_DELETED", role_id=role_id, role_name=name,
           before={"name": name}, detail=f"Deleted role '{name}'")
    pg.commit()
    access_svc.invalidate()
    return {"ok": True}


# ---------------------------------------------------------------------- users
@router.get("/users")
def list_users(request: Request, db: Session = Depends(get_db),
               pg: Session = Depends(get_minehub_db)) -> list[dict]:
    _require(db, request, "access.users.view")
    """Who holds what.

    Somebody holding a role this caller cannot see is left out of the list
    entirely, rather than shown with that role quietly stripped from their
    row. Showing them would be worse than hiding them: setting a person's
    roles REPLACES the set, so an admin who saves a superadmin's row while
    unable to see the superadmin role would silently revoke it.
    """
    everything = access_svc.is_superadmin(db, _actor(request))
    rows = pg.execute(text("""
        SELECT ua.emp_id, ua.granted_by, ua.created_at,
               r.role_id, r.code AS role_code, r.name AS role_name
        FROM user_access ua
        JOIN role r ON r.role_id = ua.role_id
        WHERE ua.valid_to IS NULL
          AND (:all OR ua.emp_id NOT IN (
                SELECT ua2.emp_id FROM user_access ua2
                  JOIN role r2 ON r2.role_id = ua2.role_id
                 WHERE ua2.valid_to IS NULL AND r2.grants_everything))
        ORDER BY ua.emp_id
    """), {"all": everything}).mappings().all()

    by_emp: dict[str, dict] = {}
    for r in rows:
        u = by_emp.setdefault(r["emp_id"], {
            "emp_id": r["emp_id"], "granted_by": r["granted_by"],
            "created_at": r["created_at"], "roles": [],
        })
        u["roles"].append({"role_id": r["role_id"], "code": r["role_code"],
                           "name": r["role_name"]})

    # Names come from the HR master in MySQL; the platform holds identity, not a
    # copy of the employee record.
    for emp_id, details in _employee_details(db, list(by_emp.keys())).items():
        if emp_id in by_emp:
            by_emp[emp_id].update(details)
    return sorted(by_emp.values(), key=lambda u: (u.get("name") or u["emp_id"]))


@router.put("/users/{emp_id}/roles")
def set_user_roles(emp_id: str, request: Request, body: dict = Body(...),
                   db: Session = Depends(get_db),
                   pg: Session = Depends(get_minehub_db)) -> dict:
    """Replace the set of roles a person holds."""
    _require(db, request, "access.users.manage")

    role_ids = [int(r) for r in (body.get("role_ids") or [])]
    actor = _actor(request)
    mine = access_svc.permissions_for(db, actor)

    if role_ids:
        rows = pg.execute(text("""
            SELECT r.role_id, r.name,
                   COALESCE((SELECT array_agg(p.code) FROM role_permission rp
                               JOIN permission p ON p.permission_id = rp.permission_id
                              WHERE rp.role_id = r.role_id), ARRAY[]::text[]) AS perms
            FROM role r WHERE r.role_id = ANY(:ids)
        """), {"ids": role_ids}).mappings().all()
        # Superadmin is more than the sum of its permissions: it also takes
        # every permission added in future. An admin who happens to hold all
        # of today's would otherwise pass the comparison below and hand out
        # permanent, self-renewing access — including back to themselves.
        if not access_svc.is_superadmin(db, actor):
            forbidden = pg.execute(text(
                "SELECT name FROM role WHERE role_id = ANY(:ids) "
                "AND grants_everything"), {"ids": role_ids}).scalars().all()
            if forbidden:
                raise HTTPException(
                    403, "Only a superadmin can grant "
                         f"{', '.join(forbidden)}. It carries every permission "
                         "the platform will ever have, not just today's.")
        if len(rows) != len(set(role_ids)):
            raise HTTPException(400, "One of those roles does not exist.")
        # You cannot hand out more than you hold, by any route.
        for r in rows:
            over = [c for c in r["perms"] if c not in mine]
            if over:
                raise HTTPException(
                    403, f"You cannot grant '{r['name']}' — it carries permissions "
                         f"you do not hold: {', '.join(over)}")

    if emp_id == actor and not role_ids:
        raise HTTPException(400, "You cannot remove your own access.")

    # Setting roles REPLACES the set, so acting on somebody whose roles you
    # cannot all see would revoke the ones you cannot. They are hidden from
    # the list; this is the same rule at the endpoint, because the list is a
    # convenience and the endpoint is the boundary.
    if not access_svc.is_superadmin(db, actor):
        hidden = pg.execute(text("""
            SELECT r.name FROM user_access ua JOIN role r ON r.role_id = ua.role_id
             WHERE ua.emp_id = :e AND ua.valid_to IS NULL AND r.grants_everything
        """), {"e": emp_id}).scalars().all()
        if hidden:
            raise HTTPException(
                403, "This person holds access only a superadmin can change.")

    before = [r[0] for r in pg.execute(text("""
        SELECT r.name FROM user_access ua JOIN role r ON r.role_id = ua.role_id
        WHERE ua.emp_id = :e ORDER BY r.name
    """), {"e": emp_id}).all()]

    pg.execute(text("DELETE FROM user_access WHERE emp_id = :e"), {"e": emp_id})
    for rid in role_ids:
        pg.execute(text("""
            INSERT INTO user_access (emp_id, role_id, granted_by)
            VALUES (:e, :r, :by) ON CONFLICT (emp_id, role_id) DO NOTHING
        """), {"e": emp_id, "r": rid, "by": actor})

    after = [r[0] for r in pg.execute(text("""
        SELECT r.name FROM user_access ua JOIN role r ON r.role_id = ua.role_id
        WHERE ua.emp_id = :e ORDER BY r.name
    """), {"e": emp_id}).all()]

    _audit(pg, request, "USER_ROLES_SET", subject_emp_id=emp_id,
           before={"roles": before}, after={"roles": after},
           detail=(f"{', '.join(before) or 'no access'} → {', '.join(after) or 'no access'}"))

    pg.commit()
    access_svc.invalidate()
    return {"ok": True, "emp_id": emp_id, "roles": len(role_ids)}


@router.delete("/users/{emp_id}")
def revoke_user(emp_id: str, request: Request,
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Remove access entirely. Not a demotion — this person can no longer sign in."""
    _require(db, request, "access.users.manage")
    if emp_id == _actor(request):
        raise HTTPException(400, "You cannot remove your own access.")

    before = [r[0] for r in pg.execute(text("""
        SELECT r.name FROM user_access ua JOIN role r ON r.role_id = ua.role_id
        WHERE ua.emp_id = :e ORDER BY r.name
    """), {"e": emp_id}).all()]

    pg.execute(text("DELETE FROM user_access WHERE emp_id = :e"), {"e": emp_id})
    _audit(pg, request, "USER_REVOKED", subject_emp_id=emp_id,
           before={"roles": before}, after={"roles": []},
           detail=f"Access removed — held {', '.join(before) or 'nothing'}")
    pg.commit()
    access_svc.invalidate()
    return {"ok": True}


# Honorifics people type and the employee master does not hold. Stripped
# before matching, because "Dr Pabitra" otherwise asks for a name containing
# the word "dr" and finds nobody at all.
TITLES = {"dr", "mr", "mrs", "ms", "miss", "shri", "sri", "smt", "er",
          "prof", "capt", "col", "major"}

# More than this many words is not a name, it is a sentence. The cost of each
# extra word is another pass over the master in the fuzzy branch.
MAX_WORDS = 6
SEARCH_LIMIT = 25

# How alike two words have to be before this will offer the match. 0.35 was
# chosen against the real master, not guessed: it is low enough that
# "pavitra"/"PABITRA" and "paridha"/"PARIDA" both carry, and high enough that
# a name sharing nothing but a common ending does not.
FUZZY_FLOOR = 0.35


def _words(term: str) -> list[str]:
    """The words worth matching on, honorifics dropped."""
    ws = [w for w in re.split(r"[^\w]+", term.lower()) if w][:MAX_WORDS]
    kept = [w for w in ws if w not in TITLES]
    # Somebody who typed nothing but a title meant it as a name. Rare, but
    # returning an empty list there would match the entire company.
    return kept or ws


@router.get("/employees")
def search_employees(request: Request, q: str = Query(""), db: Session = Depends(get_db)) -> dict:
    """Employee lookup for the add-user picker.

    THREE THINGS A PERSON TYPES THAT USED TO FIND NOBODY.

    This was one ILIKE on the whole typed string, which meant the name had to
    contain what was typed, contiguously and spelt exactly.

      * A middle name broke it. "pabitra parida" is not a substring of
        "PABITRA KUMAR PARIDA", so first-name-plus-surname -- the way anybody
        naturally searches -- returned nothing for the 157 of 970 live
        employees whose name runs to three words or more.

      * A spelling broke it. These names reach the keyboard transliterated,
        and Pabitra/Pavitra and Parida/Paridha are the same person. One
        letter out and the picker was empty.

      * An honorific broke it. "Dr Pabitra" asks for a name containing "dr".

    An empty picker reads as "this person has no employee record", which is a
    different and much more alarming statement than "try another spelling" --
    so each of these looked like a missing employee rather than a missed
    match. That is what was reported: a General Manager who "is not showing".

    So: every word must match, each word independently, and if nothing matches
    literally the words are matched by similarity instead. A word's score is
    the best it finds anywhere in the name, and the row's score is the WEAKEST
    of its words -- a name that answers "parida" perfectly and "pavitra" not
    at all must not outrank the one that answers both, which is exactly what
    whole-string similarity does here.
    """
    _require(db, request, "access.users.view")
    term = (q or "").strip()
    if len(term) < 2:
        return {"results": [], "total": 0, "fuzzy": False}
    words = _words(term)
    if not words:
        return {"results": [], "total": 0, "fuzzy": False}

    # Email is here to tell two people apart. The mine has six PABITRAs and
    # four RABINDRA PARIDAs; a name and a department do not always settle
    # which one you are about to hand the dashboard to, and the address does.
    cols = ("empid AS emp_id, empname AS name, department AS department, "
            "designation AS designation, email AS email")
    live = "(status IS NULL OR status <> 'Withdrawn')"

    with _auth_db() as s_:
        # ---- every word, literally, anywhere in the id or the name --------
        # ILIKE, not LIKE: MySQL's collation is case-insensitive and
        # Postgres's is not, so a LIKE carried over unchanged would quietly
        # match nothing typed in the wrong case.
        # The conditions are built from the word COUNT; every word itself is
        # bound, never interpolated.
        # The address is searchable, not just displayed. People identify a
        # colleague by the address they mail, and pasting one in to ask "has
        # this person got access" is the obvious thing to try.
        haystack = "(empid || ' ' || empname || ' ' || COALESCE(email, ''))"
        conds = " AND ".join(
            f"{haystack} ILIKE :w{i}" for i in range(len(words)))
        args = {f"w{i}": f"%{w}%" for i, w in enumerate(words)}
        rows = s_.execute(text(
            f"SELECT {cols} FROM {EMP_TBL} WHERE {live} AND {conds} "
            f"ORDER BY empname LIMIT {SEARCH_LIMIT}"), args).mappings().all()

        if rows:
            # How many there really are. The picker shows 25; "parida" alone
            # matches 30 people, and cutting five off without saying so is how
            # somebody concludes a colleague is not in the system.
            total = s_.execute(text(
                f"SELECT count(*) FROM {EMP_TBL} WHERE {live} AND {conds}"),
                args).scalar() or len(rows)
            return {"results": [dict(r) for r in rows],
                    "total": int(total), "fuzzy": False}

        # ---- nothing literal: match the words by similarity instead -------
        rows = s_.execute(text(f"""
            WITH typed AS (SELECT unnest(CAST(:words AS text[])) AS w)
            SELECT {cols}, score FROM (
              SELECT *, (SELECT min(best) FROM (
                           SELECT max(similarity(t.w, nw)) AS best
                             FROM typed t
                             CROSS JOIN unnest(string_to_array(lower(empname), ' ')) AS nw
                            GROUP BY t.w) per_word) AS score
                FROM {EMP_TBL} WHERE {live}) scored
             WHERE score >= :floor
             ORDER BY score DESC, empname
             LIMIT {SEARCH_LIMIT}"""),
            {"words": words, "floor": FUZZY_FLOOR}).mappings().all()

    out = [{k: v for k, v in dict(r).items() if k != "score"} for r in rows]
    return {"results": out, "total": len(out), "fuzzy": bool(out)}


# ---------------------------------------------------------------------- audit
@router.get("/login-attempts")
def login_attempts(request: Request,
                   limit: int = Query(100, le=500),
                   emp_id: str = Query(""),
                   failed_only: bool = Query(False),
                   db: Session = Depends(get_db),
                   pg: Session = Depends(get_minehub_db)) -> list[dict]:
    """Sign-in attempts, newest first. Optionally one person, or failures only.

    Behind access.users.view, the same gate as the rest of Access Control.
    This is the one place the reason for a refusal is visible: the login
    endpoint tells everybody the same thing on purpose, so that it cannot be
    used to find out which employee IDs exist.

    Names are looked up for IDs that exist. One that does not resolve is left
    as typed -- which is the interesting case, because it means somebody
    entered something that is not an employee ID at all.
    """
    _require(db, request, "access.users.view")
    where, params = ["1=1"], {"lim": limit}
    if emp_id.strip():
        where.append("empid = :e")
        params["e"] = emp_id.strip()
    if failed_only:
        where.append("outcome <> 'OK'")

    rows = pg.execute(text(f"""
        SELECT login_attempt_id, occurred_at, empid, outcome,
               ip_address, user_agent
        FROM login_attempt
        WHERE {' AND '.join(where)}
        ORDER BY occurred_at DESC
        LIMIT :lim
    """), params).mappings().all()
    out = [dict(r) for r in rows]

    ids = {r["empid"] for r in out if r["empid"]}
    if ids:
        stmt = text(
            f"SELECT empid AS empid, empname AS empname "
            f"FROM {EMP_TBL} WHERE empid IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        with _auth_db() as s_:
            names = {r[0]: r[1] for r in s_.execute(stmt, {"ids": list(ids)}).all()}
        for r in out:
            r["name"] = names.get(r["empid"])
    return out


@router.get("/audit")
def access_audit(request: Request,
                 limit: int = Query(100, le=500),
                 emp_id: str = Query(""),
                 db: Session = Depends(get_db),
                 pg: Session = Depends(get_minehub_db)) -> list[dict]:
    """Every access change, newest first. Optionally for one person."""
    _require(db, request, "access.users.view")
    where, params = ["1=1"], {"lim": limit}
    if emp_id.strip():
        where.append("(subject_emp_id = :e OR actor_emp_id = :e)")
        params["e"] = emp_id.strip()

    rows = pg.execute(text(f"""
        SELECT access_audit_id, occurred_at, actor_emp_id, action,
               subject_emp_id, role_name, before_state, after_state, detail, ip_address
        FROM access_audit
        WHERE {' AND '.join(where)}
        ORDER BY occurred_at DESC
        LIMIT :lim
    """), params).mappings().all()
    out = [dict(r) for r in rows]

    # Names come from the HR master; the trail stores identifiers only.
    ids = {r["actor_emp_id"] for r in out if r["actor_emp_id"]} |           {r["subject_emp_id"] for r in out if r["subject_emp_id"]}
    ids.discard("SYSTEM")
    names: dict[str, str] = {}
    if ids:
        stmt = text(
            f"SELECT empid AS empid, empname AS empname "
            f"FROM {EMP_TBL} WHERE empid IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        with _auth_db() as s_:
            names = {r[0]: r[1] for r in s_.execute(stmt, {"ids": list(ids)}).all()}

    for r in out:
        r["actor_name"] = names.get(r["actor_emp_id"], r["actor_emp_id"])
        r["subject_name"] = names.get(r["subject_emp_id"], r["subject_emp_id"])
    return out


@router.get("/catalogue")
def catalogue(request: Request, db: Session = Depends(get_db),
              pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, "access.users.view")
    """Roles and permissions together.

    The Roles screen needs both, and every separate request pays the whole
    middleware round trip again — session check included. One call is measurably
    faster than two against databases this far away.

    It used to get them by calling the two endpoints directly, and that broke
    this screen twice in the same way — most recently when /permissions gained
    a request and a db for its own permission check and this caller kept
    passing one argument, so the Postgres session arrived where the request
    should have been and the Roles tab answered 500 for everybody. FastAPI
    does not check internal calls; it binds what it is given.

    Both now read from plain functions that take no injectable parameters, so
    there is no slot for a dependency to land in by accident and the three
    callers cannot drift apart again.
    """
    return {"roles": _roles_visible_to(db, pg, _actor(request)),
            "permissions": _all_permissions(pg)}
