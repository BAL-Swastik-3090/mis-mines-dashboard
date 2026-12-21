"""The excavator fleet, and the month's ORE/OB assignment for each machine.

A FORM RATHER THAN AN UPLOAD, which is why there is no /preview here and the
de-silting plan has one. That plan is a month of numbers off a spreadsheet and
has to be shown back before it is stored; this is ten machines and a choice of
two, all of it visible on screen before Save is pressed. What it does share is
the shape: GET returns the fleet with the month's assignment already resolved,
so the screen opens on last month's answer rather than on blanks.

WHY GET RETURNS BOTH `stored` AND `effective`. They are different questions.
`stored` is what this month actually holds -- empty until somebody enters it.
`effective` is what the LCM would use right now, which for an unentered month
is last month's assignment carried forward. A screen that showed only the
second would make an unentered month look entered, and the person would close
it believing they had already done the thing they had not done.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import perm
from app.services import equipment_plan as svc
from app.services.equipment_plan import PlanError

# THE PATH KEEPS THE OLD NAME AND THE TAG DOES NOT, which is deliberate.
# A tag is a display label in /api/docs and changing it breaks nothing; the
# path is an identifier nine call sites depend on, and renaming it buys
# nothing a reader can see. The screen is now the OEE Master Selector and
# these endpoints are its Excavation Plan tab, so that is what the docs say.
#: Migration 137. Until it this inherited dashboard.mis from the shorter
#: /api/equipment prefix in services/auth.py. These are the three standing
#: decisions the OEE and the Lost Cost Matrix are calculated from.
VIEW = "oeemaster.view"
EDIT = "oeemaster.edit"

router = APIRouter(prefix="/api/equipment-plan",
                   tags=["OEE Master Selector"])


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


def _month(year: int, month: int) -> date:
    try:
        return date(year, month, 1)
    except ValueError:
        raise HTTPException(400, "That is not a month.")


class Assignment(BaseModel):
    equipment_name: str = Field(min_length=1, max_length=60)
    material_type: str = Field(pattern="^(ORE|OB)$")


class MonthIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    assignments: list[Assignment]


@router.get("")
def read(request: Request,
         year: int = Query(...), month: int = Query(...),
         db: Session = Depends(get_minehub_db)) -> dict:
    """The fleet, what is stored for this month, and what is in force."""
    perm.require_any(request, (VIEW, EDIT), "read the OEE master selections")
    m = _month(year, month)
    stored = {r["equipment_name"]: r for r in svc.read_month(db, m)}
    effective = svc.resolve(db, m)
    carried = {c["equipment_name"]: c["from_month"] for c in effective["carried"]}

    machines = []
    for x in svc.fleet(db):
        name = x["equipment_name"]
        machines.append({
            **x,
            # What the mine stored FOR THIS MONTH. None means not entered.
            "stored": stored.get(name, {}).get("material_type"),
            # What the LCM would use. Equal to `stored` on an entered month.
            "effective": effective["assignments"].get(name),
            # Which month `effective` came from, when it was not this one.
            "carried_from": carried.get(name),
            "entry_id": stored.get(name, {}).get("entry_id"),
            "entry_date": stored.get(name, {}).get("entry_date"),
            # Which submission last set THIS row. A row still on 1 after the
            # month has been revised twice is one nobody has touched since.
            "revision": stored.get(name, {}).get("revision"),
        })

    return {
        "month": m.isoformat(),
        "month_entered": effective["month_entered"],
        # 0 = never entered, 1 = entered once, 2+ = entered and since revised.
        # The screen needs this to say "Save" or "Save changes", and to decide
        # whether there is any history worth offering to show.
        "revision": svc.month_revision(db, m),
        "carried_from": effective["carried_from"],
        # Machines with no assignment anywhere, ever. These are the ones the
        # LCM has to leave out, and the screen must put them in front of
        # somebody rather than let them pass as a blank row.
        "unassigned": effective["unassigned"],
        "machines": machines,
    }


@router.post("")
def save(body: MonthIn, request: Request,
         db: Session = Depends(get_minehub_db)) -> dict:
    """Store the month. All active machines or none — see save_month()."""
    perm.require(request, EDIT, "set the OEE master selections")
    m = _month(body.year, body.month)
    assignments = {a.equipment_name: a.material_type for a in body.assignments}
    if len(assignments) != len(body.assignments):
        raise HTTPException(400, "The same machine appears twice.")
    try:
        changes = svc.save_month(db, m, assignments, _actor(request))
    except PlanError as exc:
        # Every problem, not the first: somebody correcting an entry should
        # correct it once rather than discover the faults one save at a time.
        raise HTTPException(400, {"message": "The month was not saved.",
                                  "problems": exc.problems})
    return {**changes, "entry_id": _actor(request)}


@router.get("/history")
def read_history(request: Request,
                 year: int | None = Query(None), month: int | None = Query(None),
                 equipment_name: str | None = Query(None),
                 limit: int = Query(200, ge=1, le=1000),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """Every edit to the plan, newest first.

    Both filters are optional and combine: a month answers "what has been
    changed in this plan", a machine answers "when did this one move between
    ore and overburden", and the two together narrow to a single row's story.
    """
    perm.require_any(request, (VIEW, EDIT), "read the OEE master selections")
    m = _month(year, month) if year and month else None
    rows = svc.history(db, m, equipment_name, limit)
    return {"month": m.isoformat() if m else None,
            "equipment_name": equipment_name,
            "count": len(rows), "history": rows}


@router.get("/fleet")
def fleet(request: Request,
          include_inactive: bool = Query(False),
          db: Session = Depends(get_minehub_db)) -> dict:
    """The equipment master itself, for a screen that manages the fleet."""
    perm.require_any(request, (VIEW, EDIT), "read the OEE master selections")
    return {"machines": svc.fleet(db, include_inactive=include_inactive)}


# ── Diversions: a machine blocked from its planned material ─────────────────
# These live under this router, and therefore under this screen's own
# oeemaster.view / oeemaster.edit, because declaring a diversion is the
# ALTERNATIVE to editing the assignment above and belongs beside it. Giving it
# its own prefix would have needed a second rule in main.py and would have let
# somebody hold one permission without the other -- which is exactly the pair
# that must never come apart, since the whole design is that one of the two
# actions is taken INSTEAD of the other.
from app.services import equipment_diversion as dsvc           # noqa: E402
from app.services.equipment_diversion import DiversionError     # noqa: E402


class DiversionIn(BaseModel):
    equipment_name: str = Field(min_length=1, max_length=120)
    nominal_material: str = Field(pattern="^(ORE|OB)$")
    worked_material: str = Field(pattern="^(ORE|OB)$")
    reason_column: str = Field(min_length=1, max_length=60)
    from_date: date
    to_date: date | None = None
    remark: str | None = Field(default=None, max_length=4000)


class CloseIn(BaseModel):
    to_date: date


def _problem(e: DiversionError):
    """Every problem at once, the same shape the rest of the entry screens use."""
    raise HTTPException(422, detail={"message": "The diversion was not saved.",
                                     "problems": e.problems})


@router.get("/diversion/reasons")
def diversion_reasons(request: Request,
                      db: Session = Depends(get_minehub_db)) -> dict:
    """The loss heads a diversion can be blamed on -- the shift report's own."""
    perm.require_any(request, (VIEW, EDIT), "read the OEE master selections")
    return {"reasons": dsvc.reasons(db)}


@router.get("/diversion")
def diversion_list(request: Request,
                   open_only: bool = Query(False),
                   db: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (VIEW, EDIT), "read the OEE master selections")
    return {"diversions": dsvc.listing(db, open_only=open_only)}


@router.get("/diversion/effect")
def diversion_effect(request: Request,
                     from_date: date = Query(..., alias="from"),
                     to_date: date = Query(..., alias="to"),
                     db: Session = Depends(get_minehub_db)) -> dict:
    """Shift by shift, what the declarations actually charge.

    So the figure on the matrix can be audited rather than taken on trust --
    the hours are derived, and a derived number nobody can open is a number
    nobody should believe.
    """
    perm.require_any(request, (VIEW, EDIT), "read the OEE master selections")
    rows = dsvc.breakdown(db, from_date, to_date)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "shifts": rows,
        "total_charged_hours": round(sum(r["charged_hrs"] for r in rows), 2),
        "by_head": [
            {"reason_column": k[0], "material_lost": k[1], "hours": v}
            for k, v in sorted(dsvc.diverted_hours(db, from_date, to_date).items())
        ],
    }


@router.post("/diversion")
def diversion_create(request: Request, body: DiversionIn,
                     db: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (EDIT,), "enter the OEE master selections")
    try:
        return dsvc.save(db, body.model_dump(mode="json"), _actor(request))
    except DiversionError as e:
        _problem(e)


@router.put("/diversion/{diversion_id}")
def diversion_update(request: Request, diversion_id: int, body: DiversionIn,
                     db: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (EDIT,), "enter the OEE master selections")
    try:
        return dsvc.save(db, body.model_dump(mode="json"), _actor(request),
                         diversion_id=diversion_id)
    except DiversionError as e:
        _problem(e)


@router.post("/diversion/{diversion_id}/close")
def diversion_close(request: Request, diversion_id: int, body: CloseIn,
                    db: Session = Depends(get_minehub_db)) -> dict:
    """The restriction lifted. Hours already charged stand."""
    perm.require_any(request, (EDIT,), "enter the OEE master selections")
    try:
        return dsvc.close(db, diversion_id, body.to_date, _actor(request))
    except DiversionError as e:
        _problem(e)


@router.delete("/diversion/{diversion_id}")
def diversion_delete(request: Request, diversion_id: int,
                     db: Session = Depends(get_minehub_db)) -> dict:
    """Declared in error. The history row keeps what it said."""
    perm.require_any(request, (EDIT,), "enter the OEE master selections")
    try:
        return dsvc.remove(db, diversion_id, _actor(request))
    except DiversionError as e:
        _problem(e)


@router.get("/diversion/{diversion_id}/history")
def diversion_history(request: Request, diversion_id: int,
                      db: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (VIEW, EDIT), "read the OEE master selections")
    return {"history": dsvc.history(db, diversion_id)}
