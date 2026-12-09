"""Mines access-role management (admin only — enforced by the middleware in main.py).

Roles are additive: every employee with valid intranet credentials is a viewer
without a row here. This table only records who has been elevated, so it stays
small and an empty table is a safe state rather than a lockout.
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.services import auth as auth_svc
from app.services.auth import (EMP_TBL, PAGE_TBL, PAGES, ROLE_RANK, ROLE_TBL,
                               _auth_db)

router = APIRouter(prefix="/api/roles", tags=["Roles"])


@router.get("")
def list_roles(db: Session = Depends(get_db)) -> list[dict]:
    """Everyone with an explicitly assigned role, with their HR details."""
    # array_position where MySQL had FIELD(): same ordering, and both put a
    # role outside the list last. This join only works because BOTH sides are
    # in Postgres now -- the role table in minehub, the employee details in
    # sap_odata_api. A cross-database join is not a thing, so if either had
    # stayed on MySQL this query would have had to become two.
    with _auth_db() as s_:
        rows = s_.execute(text(
            f"""SELECT r.emp_id, r.role, r.updated_by, r.updated_at,
                       e.empname AS name, e.department AS department,
                       e.designation AS designation
                FROM {ROLE_TBL} r
                LEFT JOIN {EMP_TBL} e ON e.empid = r.emp_id
                ORDER BY array_position(
                             ARRAY['superadmin','admin','manager','viewer'],
                             r.role),
                         r.emp_id""")).mappings().all()
    return [dict(r) for r in rows]


@router.get("/employees")
def search_employees(q: str = Query("", min_length=0), db: Session = Depends(get_db)) -> list[dict]:
    """Employee lookup for the assign-role picker. Capped — this table is large."""
    term = (q or "").strip()
    if len(term) < 2:
        return []
    # STATUS here is 'Active' / 'Withdrawn' — NOT the 'A' flag used by
    # intranet_user_login. Filtering on 'A' matched nothing and the search
    # silently returned no one. Excluding 'Withdrawn' rather than requiring
    # 'Active' keeps the handful of rows with a NULL status visible instead of
    # making those people unassignable for a reason nobody could see.
    # ILIKE, not LIKE. MySQL's collation is case-insensitive and Postgres's is
    # not, so a LIKE carried over unchanged would quietly stop matching
    # anything typed in the wrong case -- the picker would just look empty.
    with _auth_db() as s_:
        rows = s_.execute(text(
            f"""SELECT empid AS emp_id, empname AS name, department AS department,
                       designation AS designation, status AS status
                FROM {EMP_TBL}
                WHERE (empid ILIKE :like OR empname ILIKE :like)
                  AND (status IS NULL OR status <> 'Withdrawn')
                ORDER BY empname LIMIT 25"""),
            {"like": f"%{term}%"}).mappings().all()
    return [dict(r) for r in rows]


@router.put("")
def set_role(request: Request, body: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    emp_id = str(body.get("emp_id") or "").strip()
    role = str(body.get("role") or "").strip().lower()
    if not emp_id:
        raise HTTPException(400, "emp_id is required.")
    if role not in ROLE_RANK:
        raise HTTPException(400, f"role must be one of {sorted(ROLE_RANK)}.")

    by = getattr(request.state, "emp_id", None)

    # Without this an admin could grant themselves superadmin: /api/roles only
    # requires admin, so the escalation would be one request. A role may only be
    # granted by someone who already holds it or better.
    granter = auth_svc.mines_role(db, by) if by else "viewer"
    if ROLE_RANK.get(role, 99) > ROLE_RANK.get(granter, 0):
        raise HTTPException(
            403, f"You cannot grant '{role}' — it is above your own access level.")

    if emp_id == by and ROLE_RANK.get(role, 0) < ROLE_RANK.get(granter, 0):
        # Removing your own admin with no other admin left would lock the screen
        # away from everyone and need a DBA to undo.
        raise HTTPException(400, "You cannot reduce your own access level.")

    # ON CONFLICT where MySQL had ON DUPLICATE KEY UPDATE.
    with _auth_db() as s_:
        s_.execute(text(
            f"""INSERT INTO {ROLE_TBL} (emp_id, role, updated_by, updated_at)
                VALUES (:e, :r, :by, NOW())
                ON CONFLICT (emp_id) DO UPDATE
                   SET role = EXCLUDED.role,
                       updated_by = EXCLUDED.updated_by,
                       updated_at = NOW()"""),
            {"e": emp_id, "r": role, "by": by})
        s_.commit()
    return {"ok": True, "emp_id": emp_id, "role": role}


@router.delete("/{emp_id}")
def delete_role(emp_id: str, request: Request, db: Session = Depends(get_db)) -> dict:
    """Remove someone's access entirely.

    Not a demotion: the dashboard is invite-only, so deleting the row means this
    person can no longer sign in at all.
    """
    if emp_id == getattr(request.state, "emp_id", None):
        raise HTTPException(400, "You cannot remove your own admin access.")
    with _auth_db() as s_:
        s_.execute(text(f"DELETE FROM {ROLE_TBL} WHERE emp_id = :e"), {"e": emp_id})
        s_.commit()
    return {"ok": True, "emp_id": emp_id}


# ------------------------------------------------------------------ page access
@router.get("/pages")
def get_page_access(db: Session = Depends(get_db)) -> dict:
    """The role x page matrix, plus the labels the UI renders.

    Any (role, page) with no row is reported as allowed, matching the fallback in
    the service — the absence of configuration must not read as "denied".
    """
    with _auth_db() as s_:
        rows = s_.execute(text(
            f"SELECT role, page, allowed FROM {PAGE_TBL}")).mappings().all()
    stored = {(r["role"], r["page"]): bool(r["allowed"]) for r in rows}
    return {
        "roles": sorted(ROLE_RANK, key=lambda r: ROLE_RANK[r]),
        "pages": [{"id": p, "label": auth_svc.PAGE_LABELS.get(p, p)} for p in PAGES],
        "matrix": {role: {p: stored.get((role, p), True) for p in PAGES}
                   for role in ROLE_RANK},
    }


@router.put("/pages")
def set_page_access(request: Request, body: dict = Body(...),
                    db: Session = Depends(get_db)) -> dict:
    """Replace the matrix. Body: {"matrix": {role: {page: bool}}}."""
    matrix = body.get("matrix")
    if not isinstance(matrix, dict):
        raise HTTPException(400, "matrix is required.")

    by = getattr(request.state, "emp_id", None)
    updates = []
    for role, pages in matrix.items():
        if role not in ROLE_RANK:
            raise HTTPException(400, f"Unknown role '{role}'.")
        if not isinstance(pages, dict):
            raise HTTPException(400, f"matrix['{role}'] must be an object.")
        for page, allowed in pages.items():
            if page not in PAGES:
                raise HTTPException(400, f"Unknown page '{page}'.")
            updates.append({"r": role, "p": page, "a": 1 if allowed else 0, "by": by})

    # An admin who removes their own access to every page would be left unable to
    # reach the screen that undoes it.
    admin_pages = [u for u in updates if u["r"] == "admin" and u["a"]]
    if not admin_pages and any(u["r"] == "admin" for u in updates):
        raise HTTPException(400, "Admin must keep access to at least one page.")

    with _auth_db() as s_:
        for u in updates:
            s_.execute(text(
                f"""INSERT INTO {PAGE_TBL} (role, page, allowed, updated_by, updated_at)
                    VALUES (:r, :p, :a, :by, NOW())
                    ON CONFLICT (role, page) DO UPDATE
                       SET allowed = EXCLUDED.allowed,
                           updated_by = EXCLUDED.updated_by,
                           updated_at = NOW()"""), u)
        s_.commit()

    # Takes effect immediately rather than after the 60s cache TTL.
    auth_svc.invalidate_page_access()
    return {"ok": True, "updated": len(updates)}
