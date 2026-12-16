"""The preventive-maintenance plan, for the mine and for COB.

WHAT THIS IS NOT. It is not a maintenance system. SAP's PM module is, and it
already holds the task lists, the plan numbers, the due dates and the
completion record. This screen answers the one question SAP has no view of:
given everything that falls due this month, which day should each service
actually happen on, so that the mine can still work?

Three things live here.

    THE PLANS      what comes round and how often. Imported from SAP's own
                   calls where SAP has them; typed by hand where it does not,
                   which is the whole hired fleet — SANY, TATA-490, the two
                   TATA-350s, the 210, and every PRIMA.
    THE MONTH      the calendar and the machine-by-day grid, generated under
                   the mine's rules and movable by hand afterwards.
    THE RULES      how many machines of a class may be down at once, which
                   days are closed, and what the month may not do.

A SLOT A PERSON MOVED IS NEVER MOVED BACK. Regenerating a month replaces what
the engine placed and leaves every hand-placed service exactly where it is —
a planner who moved a PM did so for a reason the engine does not know.
"""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.minehub_db import get_minehub_db
from app.services import access as access_svc
from app.services import pm_schedule as pm

router = APIRouter(prefix="/api/pm", tags=["PM Plan"])

VIEW = "pm.view"
MANAGE = "pm.manage"

STATUSES = ("PLANNED", "DONE", "SKIPPED")


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


def _require(db: Session, request: Request, code: str) -> None:
    if not access_svc.has_permission(db, _actor(request), code):
        raise HTTPException(403, f"This needs the '{code}' permission.")


def _month(value: str | None) -> date:
    """"2027-01" or "2027-01-01" or nothing at all -> the first of a month."""
    if not value:
        today = date.today()
        return today.replace(day=1)
    txt = value.strip()
    for fmt in ("%Y-%m", "%Y-%m-%d"):
        try:
            return datetime.strptime(txt, fmt).date().replace(day=1)
        except ValueError:
            continue
    raise HTTPException(400, f"'{value}' is not a month. Use YYYY-MM.")


def _scope(value: str) -> str:
    try:
        return pm._norm_scope(value)
    except ValueError:
        raise HTTPException(400, "scope must be MINES or COB.")


# ---------------------------------------------------------------------------
# The month: the calendar and the grid
# ---------------------------------------------------------------------------
@router.get("/month")
def month_view(request: Request,
               scope: str = Query("MINES"),
               month: str | None = Query(None),
               db: Session = Depends(get_db),
               pg: Session = Depends(get_minehub_db)) -> dict:
    """Everything one month's screen draws, in a single read.

    The day calendar and the machine-by-day grid come out of the same query on
    purpose: two queries for one month would eventually disagree, and the first
    person to notice would be somebody standing at a machine.
    """
    _require(db, request, VIEW)
    return pm.month_view(pg, _month(month), _scope(scope))


@router.post("/generate")
def generate(request: Request, body: dict = Body(...),
             db: Session = Depends(get_db),
             pg: Session = Depends(get_minehub_db)) -> dict:
    """Place the month. Keeps whatever a person placed by hand."""
    _require(db, request, MANAGE)
    scope = _scope(body.get("scope") or "MINES")
    out = pm.generate(pg, _month(body.get("month")), scope, _actor(request))
    out["view"] = pm.month_view(pg, _month(body.get("month")), scope)
    return out


# ---------------------------------------------------------------------------
# The plans
# ---------------------------------------------------------------------------
@router.get("/plans")
def plans(request: Request,
          scope: str = Query("MINES"),
          include_inactive: bool = Query(False),
          db: Session = Depends(get_db),
          pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, VIEW)
    sc = _scope(scope)
    rows = [dict(r) for r in pg.execute(text(
        "SELECT pm_plan_id, scope, equipment_name, equipment_class, "
        "       sap_equipment_no, sap_maintenance_plan, plan_text, work_centre, "
        "       cycle_days, duration_days, place_order, last_done_on, source, "
        "       is_active, remarks "
        "  FROM pm_plan WHERE scope = :s AND (:all OR is_active) "
        " ORDER BY place_order, lower(equipment_name), lower(plan_text)"
    ), {"s": sc, "all": include_inactive}).mappings()]
    for r in rows:
        r["duration_days"] = float(r["duration_days"])
        r["last_done_on"] = r["last_done_on"].isoformat() if r["last_done_on"] else None
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["equipment_class"]] = counts.get(r["equipment_class"], 0) + 1
    return {"scope": sc, "plans": rows, "by_class": counts,
            "from_sap": sum(1 for r in rows if r["source"] == "SAP"),
            "local": sum(1 for r in rows if r["source"] == "LOCAL")}


@router.get("/plans/from-sap")
def preview_import(request: Request,
                   scope: str = Query("MINES"),
                   db: Session = Depends(get_db),
                   pg: Session = Depends(get_minehub_db)) -> dict:
    """What an import would bring in, without bringing it in.

    Worth looking at before the first import of a scope: it is read straight
    off SAP's own calls, and the cycle it reports is the median gap between
    them, not something anybody typed.
    """
    _require(db, request, VIEW)
    sc = _scope(scope)
    found = pm.learn_from_sap(pg, sc)
    for p in found:
        p["last_done_on"] = p["last_done_on"].isoformat() if p["last_done_on"] else None
    return {"scope": sc, "found": len(found), "plans": found,
            "plant": pm.PLANT[sc], "work_centres": list(pm.WORK_CENTRES[sc])}


@router.post("/plans/import")
def import_from_sap(request: Request, body: dict = Body(default={}),
                    db: Session = Depends(get_db),
                    pg: Session = Depends(get_minehub_db)) -> dict:
    """Bring SAP's plans in, or refresh the ones already here.

    Safe to run again. A plan somebody typed by hand is left alone — the hired
    fleet's plans exist only because a person entered them, and an import that
    overwrote those would quietly delete the only record they have.
    """
    _require(db, request, MANAGE)
    return pm.import_plans(pg, _scope(body.get("scope") or "MINES"),
                           _actor(request))


@router.post("/plans")
def create_plan(request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Add a plan SAP does not hold. This is how the hired fleet gets one."""
    _require(db, request, MANAGE)
    scope = _scope(body.get("scope") or "MINES")
    name = (body.get("equipment_name") or "").strip()
    task = (body.get("plan_text") or "").strip()
    if not name:
        raise HTTPException(400, "Name the machine this plan is for.")
    if not task:
        raise HTTPException(400, "Say what the service is.")
    cls = (body.get("equipment_class") or "OTHER").upper()
    if cls not in pm.CLASSES:
        raise HTTPException(400, f"equipment_class must be one of {pm.CLASSES}.")
    try:
        cycle = int(body.get("cycle_days") or 0)
    except (TypeError, ValueError):
        cycle = 0
    if not 1 <= cycle <= 366:
        raise HTTPException(400, "How often it comes round, in days, 1 to 366.")

    clash = pg.execute(text(
        "SELECT equipment_name, plan_text FROM pm_plan "
        " WHERE scope = :s AND lower(btrim(equipment_name)) = lower(btrim(:e)) "
        "   AND lower(btrim(plan_text)) = lower(btrim(:t))"
    ), {"s": scope, "e": name, "t": task}).mappings().first()
    if clash:
        raise HTTPException(409, f"'{clash['equipment_name']}' already has a "
                                 f"plan called '{clash['plan_text']}'.")

    row = pg.execute(text(
        "INSERT INTO pm_plan (scope, equipment_name, equipment_class, plan_text, "
        "  work_centre, cycle_days, duration_days, place_order, last_done_on, "
        "  source, remarks, created_by, updated_by) "
        "VALUES (:s, :e, :cl, :t, :w, :c, :dur, :po, :ld, 'LOCAL', :rm, :by, :by) "
        "RETURNING pm_plan_id"
    ), {"s": scope, "e": name, "cl": cls, "t": task,
        "w": (body.get("work_centre") or "").strip() or None,
        "c": cycle, "dur": body.get("duration_days") or 1,
        "po": body.get("place_order") or pm._default_order(cls),
        "ld": body.get("last_done_on") or None,
        "rm": (body.get("remarks") or "").strip() or None,
        "by": _actor(request)}).scalar()
    pg.commit()
    return {"pm_plan_id": row, "created": True}


_PLAN_FIELDS = {
    "equipment_name": "equipment_name", "equipment_class": "equipment_class",
    "plan_text": "plan_text", "work_centre": "work_centre",
    "cycle_days": "cycle_days", "duration_days": "duration_days",
    "place_order": "place_order", "last_done_on": "last_done_on",
    "is_active": "is_active", "remarks": "remarks",
}


@router.patch("/plans/{pm_plan_id}")
def update_plan(pm_plan_id: int, request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Change a plan. Only the fields sent are touched.

    Changing a SAP-sourced plan's cycle is allowed and is sometimes right — the
    median of SAP's calls is a description of what happened, not a decision —
    but the next import will set it back, so the plan is flipped to LOCAL to
    say that the mine now owns this figure.
    """
    _require(db, request, MANAGE)
    cur = pg.execute(text(
        "SELECT * FROM pm_plan WHERE pm_plan_id = :id"
    ), {"id": pm_plan_id}).mappings().first()
    if not cur:
        raise HTTPException(404, "No such plan.")

    sets, params = [], {"id": pm_plan_id, "by": _actor(request)}
    for key, col in _PLAN_FIELDS.items():
        if key not in body:
            continue
        val = body[key]
        if key == "equipment_class":
            val = (val or "OTHER").upper()
            if val not in pm.CLASSES:
                raise HTTPException(400, f"equipment_class must be one of {pm.CLASSES}.")
        if key == "cycle_days":
            try:
                val = int(val)
            except (TypeError, ValueError):
                raise HTTPException(400, "cycle_days must be a whole number of days.")
            if not 1 <= val <= 366:
                raise HTTPException(400, "cycle_days must be between 1 and 366.")
        if key in ("equipment_name", "plan_text"):
            val = (val or "").strip()
            if not val:
                raise HTTPException(400, f"{key.replace('_', ' ')} cannot be empty.")
        sets.append(f"{col} = :{key}")
        params[key] = val

    if not sets:
        return {"pm_plan_id": pm_plan_id, "changed": False}

    # The mine's figure now, not SAP's. Said out loud rather than discovered
    # when the next import silently reverts it.
    took_over = False
    if cur["source"] == "SAP" and "cycle_days" in body:
        sets.append("source = 'LOCAL'")
        took_over = True

    pg.execute(text(f"UPDATE pm_plan SET {', '.join(sets)}, updated_by = :by "
                    f" WHERE pm_plan_id = :id"), params)
    pg.commit()
    return {"pm_plan_id": pm_plan_id, "changed": True,
            "now_local": took_over,
            "note": ("The cycle is now the mine's figure, so an import will no "
                     "longer overwrite it.") if took_over else None}


@router.delete("/plans/{pm_plan_id}")
def delete_plan(pm_plan_id: int, request: Request,
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Retire a plan, or remove it outright if nothing was ever placed from it.

    Retiring is the default and deleting is not offered where there is history,
    because a service that happened is a fact about a machine, and a plan with
    its slots gone cannot explain why the machine was in the workshop.
    """
    _require(db, request, MANAGE)
    row = pg.execute(text(
        "SELECT p.equipment_name, p.plan_text, p.is_active, "
        "       (SELECT count(*) FROM pm_slot s WHERE s.pm_plan_id = p.pm_plan_id) AS slots "
        "  FROM pm_plan p WHERE p.pm_plan_id = :id"
    ), {"id": pm_plan_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such plan.")

    if row["slots"]:
        pg.execute(text("UPDATE pm_plan SET is_active = FALSE, updated_by = :by "
                        " WHERE pm_plan_id = :id"),
                   {"id": pm_plan_id, "by": _actor(request)})
        pg.commit()
        n = row["slots"]
        return {"retired": True, "deleted": False, "slots": n,
                "note": (f"Retired rather than deleted: {n} service"
                         f"{'s have' if n != 1 else ' has'} been scheduled "
                         f"from it, and those stay on the record.")}

    pg.execute(text("DELETE FROM pm_plan WHERE pm_plan_id = :id"), {"id": pm_plan_id})
    pg.commit()
    return {"retired": False, "deleted": True,
            "note": f"'{row['plan_text']}' removed — nothing was ever scheduled from it."}


# ---------------------------------------------------------------------------
# The slots
# ---------------------------------------------------------------------------
@router.post("/slots")
def add_slot(request: Request, body: dict = Body(...),
             db: Session = Depends(get_db),
             pg: Session = Depends(get_minehub_db)) -> dict:
    """Put a service on a day by hand. It will survive a regeneration."""
    _require(db, request, MANAGE)
    plan_id = body.get("pm_plan_id")
    on = body.get("on_date")
    if not plan_id or not on:
        raise HTTPException(400, "Name the plan and the day.")
    try:
        on_date = datetime.strptime(str(on)[:10], "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, f"'{on}' is not a date.")
    if not pg.execute(text("SELECT 1 FROM pm_plan WHERE pm_plan_id = :id"),
                      {"id": plan_id}).first():
        raise HTTPException(404, "No such plan.")

    existing = pg.execute(text(
        "SELECT pm_slot_id FROM pm_slot WHERE pm_plan_id = :p AND on_date = :d"
    ), {"p": plan_id, "d": on_date}).scalar()
    if existing:
        raise HTTPException(409, "That service is already on that day.")

    new_id = pg.execute(text(
        "INSERT INTO pm_slot (pm_plan_id, plan_month, on_date, status, "
        "  placed_by, reason, created_by, updated_by) "
        "VALUES (:p, :m, :d, 'PLANNED', 'HAND', :r, :by, :by) "
        "RETURNING pm_slot_id"
    ), {"p": plan_id, "m": on_date.replace(day=1), "d": on_date,
        "r": (body.get("reason") or "").strip() or "Put here by hand.",
        "by": _actor(request)}).scalar()
    pg.commit()
    return {"pm_slot_id": new_id, "created": True}


@router.patch("/slots/{pm_slot_id}")
def update_slot(pm_slot_id: int, request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Move a service, or record that it was done or skipped.

    Moving one marks it hand-placed, so a later regeneration leaves it alone.
    Marking it done moves the plan's anchor too — the next service is counted
    from when this one actually happened, not from when it was meant to.
    """
    _require(db, request, MANAGE)
    cur = pg.execute(text(
        "SELECT s.*, p.equipment_name, p.plan_text, p.cycle_days "
        "  FROM pm_slot s JOIN pm_plan p USING (pm_plan_id) "
        " WHERE s.pm_slot_id = :id"
    ), {"id": pm_slot_id}).mappings().first()
    if not cur:
        raise HTTPException(404, "No such service on the calendar.")

    sets, params = [], {"id": pm_slot_id, "by": _actor(request)}
    moved_to = None

    if "on_date" in body:
        try:
            moved_to = datetime.strptime(str(body["on_date"])[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            raise HTTPException(400, f"'{body['on_date']}' is not a date.")
        clash = pg.execute(text(
            "SELECT 1 FROM pm_slot WHERE pm_plan_id = :p AND on_date = :d "
            "  AND pm_slot_id <> :id"
        ), {"p": cur["pm_plan_id"], "d": moved_to, "id": pm_slot_id}).first()
        if clash:
            raise HTTPException(409, f"{cur['equipment_name']} already has this "
                                     f"service on {moved_to:%d %b %Y}.")
        sets += ["on_date = :on_date", "plan_month = :pm_month",
                 "placed_by = 'HAND'", "is_clash = FALSE",
                 "reason = :reason"]
        params["on_date"] = moved_to
        params["pm_month"] = moved_to.replace(day=1)
        params["reason"] = (body.get("reason") or "").strip() or \
            f"Moved here by hand from {cur['on_date']:%d %b}."

    if "status" in body:
        st = (body["status"] or "").upper()
        if st not in STATUSES:
            raise HTTPException(400, f"status must be one of {STATUSES}.")
        sets.append("status = :status")
        params["status"] = st
        if st == "DONE":
            done = body.get("done_on") or (moved_to or cur["on_date"])
            if isinstance(done, str):
                try:
                    done = datetime.strptime(done[:10], "%Y-%m-%d").date()
                except ValueError:
                    raise HTTPException(400, f"'{body.get('done_on')}' is not a date.")
            sets.append("done_on = :done_on")
            params["done_on"] = done
        else:
            sets.append("done_on = NULL")

    if not sets:
        return {"pm_slot_id": pm_slot_id, "changed": False}

    pg.execute(text(f"UPDATE pm_slot SET {', '.join(sets)}, updated_by = :by "
                    f" WHERE pm_slot_id = :id"), params)

    # A completed service is the new anchor. Only ever forward: recording an
    # old one late must not drag the next due date backwards.
    anchor_moved = False
    if params.get("status") == "DONE":
        anchor_moved = bool(pg.execute(text(
            "UPDATE pm_plan SET last_done_on = :d, updated_by = :by "
            " WHERE pm_plan_id = :p "
            "   AND (last_done_on IS NULL OR last_done_on < :d) "
            "RETURNING pm_plan_id"
        ), {"d": params["done_on"], "p": cur["pm_plan_id"],
            "by": _actor(request)}).first())

    pg.commit()
    return {"pm_slot_id": pm_slot_id, "changed": True,
            "anchor_moved": anchor_moved,
            "note": (f"Next {cur['plan_text']} is due about "
                     f"{cur['cycle_days']} days from "
                     f"{params['done_on']:%d %b %Y}.") if anchor_moved else None}


@router.delete("/slots/{pm_slot_id}")
def delete_slot(pm_slot_id: int, request: Request,
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    """Take a service off the calendar.

    A regeneration will put an engine-placed one back; that is the difference
    between removing it and marking it skipped, and the reply says so rather
    than letting somebody discover it.
    """
    _require(db, request, MANAGE)
    row = pg.execute(text(
        "SELECT placed_by FROM pm_slot WHERE pm_slot_id = :id"
    ), {"id": pm_slot_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such service on the calendar.")
    pg.execute(text("DELETE FROM pm_slot WHERE pm_slot_id = :id"), {"id": pm_slot_id})
    pg.commit()
    return {"deleted": True,
            "note": ("Removed. Generating the month again will place it once "
                     "more — mark it skipped instead if it is not to happen."
                     if row["placed_by"] == "ENGINE" else "Removed.")}


# ---------------------------------------------------------------------------
# The rules and the closed days
# ---------------------------------------------------------------------------
@router.get("/rules")
def rules(request: Request, scope: str = Query("MINES"),
          db: Session = Depends(get_db),
          pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, VIEW)
    sc = _scope(scope)
    return {"scope": sc, "rules": [dict(r) for r in pg.execute(text(
        "SELECT pm_rule_id, scope, equipment_class, max_per_day, min_available, "
        "       allow_sunday, allow_holiday, remarks "
        "  FROM pm_rule WHERE scope = :s "
        " ORDER BY equipment_class NULLS LAST"
    ), {"s": sc}).mappings()]}


@router.patch("/rules/{pm_rule_id}")
def update_rule(pm_rule_id: int, request: Request, body: dict = Body(...),
                db: Session = Depends(get_db),
                pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, MANAGE)
    if not pg.execute(text("SELECT 1 FROM pm_rule WHERE pm_rule_id = :id"),
                      {"id": pm_rule_id}).first():
        raise HTTPException(404, "No such rule.")
    sets, params = [], {"id": pm_rule_id, "by": _actor(request)}
    for key in ("max_per_day", "min_available", "allow_sunday",
                "allow_holiday", "remarks"):
        if key not in body:
            continue
        val = body[key]
        if key == "max_per_day":
            try:
                val = int(val)
            except (TypeError, ValueError):
                raise HTTPException(400, "max_per_day must be a whole number.")
            if val < 1:
                raise HTTPException(400, "At least one machine a day, or the "
                                         "month can never be scheduled.")
        if key == "min_available" and val not in (None, ""):
            try:
                val = int(val)
            except (TypeError, ValueError):
                raise HTTPException(400, "min_available must be a whole number.")
        sets.append(f"{key} = :{key}")
        params[key] = val if val != "" else None
    if not sets:
        return {"pm_rule_id": pm_rule_id, "changed": False}
    pg.execute(text(f"UPDATE pm_rule SET {', '.join(sets)}, updated_at = now(), "
                    f" updated_by = :by WHERE pm_rule_id = :id"), params)
    pg.commit()
    return {"pm_rule_id": pm_rule_id, "changed": True,
            "note": "Generate the month again for this to take effect."}


@router.get("/blackouts")
def blackouts(request: Request, scope: str = Query("MINES"),
              month: str | None = Query(None),
              db: Session = Depends(get_db),
              pg: Session = Depends(get_minehub_db)) -> dict:
    """The days nothing may be taken down, and the holidays alongside them.

    Holidays are shown here as well as blackouts because they close a day for
    the same practical reason, and somebody looking for "why can nothing go on
    the 26th" should not have to know which of two tables to open.
    """
    _require(db, request, VIEW)
    sc = _scope(scope)
    first, last = pm.month_bounds(_month(month))
    rows = [dict(r) for r in pg.execute(text(
        "SELECT pm_blackout_id, scope, on_date, reason, created_by "
        "  FROM pm_blackout WHERE scope IN (:s, 'ALL') "
        "   AND on_date BETWEEN :a AND :b ORDER BY on_date"
    ), {"s": sc, "a": first, "b": last}).mappings()]
    for r in rows:
        r["on_date"] = r["on_date"].isoformat()
    hol = [{"on_date": r["holiday_date"].isoformat(), "name": r["name"],
            "kind": r["kind"]}
           for r in pg.execute(text(
               "SELECT holiday_date, name, kind FROM holiday "
               " WHERE stops_work AND holiday_date BETWEEN :a AND :b "
               " ORDER BY holiday_date"
           ), {"a": first, "b": last}).mappings()]
    return {"scope": sc, "month": first.isoformat(),
            "blackouts": rows, "holidays": hol}


@router.post("/blackouts")
def add_blackout(request: Request, body: dict = Body(...),
                 db: Session = Depends(get_db),
                 pg: Session = Depends(get_minehub_db)) -> dict:
    """Close a day. A blasting day above all — there is no blasting calendar
    anywhere on the platform, so these are typed."""
    _require(db, request, MANAGE)
    sc = (body.get("scope") or "MINES").upper()
    if sc not in ("MINES", "COB", "ALL"):
        raise HTTPException(400, "scope must be MINES, COB or ALL.")
    reason = (body.get("reason") or "").strip()
    if not reason:
        raise HTTPException(400, "Say why the day is closed — it is the reason "
                                 "the calendar will give for moving a service.")
    try:
        on_date = datetime.strptime(str(body.get("on_date"))[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        raise HTTPException(400, f"'{body.get('on_date')}' is not a date.")

    existing = pg.execute(text(
        "SELECT reason FROM pm_blackout WHERE scope = :s AND on_date = :d"
    ), {"s": sc, "d": on_date}).scalar()
    if existing:
        raise HTTPException(409, f"{on_date:%d %b %Y} is already closed: {existing}")

    new_id = pg.execute(text(
        "INSERT INTO pm_blackout (scope, on_date, reason, created_by) "
        "VALUES (:s, :d, :r, :by) RETURNING pm_blackout_id"
    ), {"s": sc, "d": on_date, "r": reason, "by": _actor(request)}).scalar()
    pg.commit()
    return {"pm_blackout_id": new_id, "created": True,
            "note": "Generate the month again to move anything already on it."}


@router.delete("/blackouts/{pm_blackout_id}")
def delete_blackout(pm_blackout_id: int, request: Request,
                    db: Session = Depends(get_db),
                    pg: Session = Depends(get_minehub_db)) -> dict:
    _require(db, request, MANAGE)
    if not pg.execute(text("SELECT 1 FROM pm_blackout WHERE pm_blackout_id = :id"),
                      {"id": pm_blackout_id}).first():
        raise HTTPException(404, "No such closed day.")
    pg.execute(text("DELETE FROM pm_blackout WHERE pm_blackout_id = :id"),
               {"id": pm_blackout_id})
    pg.commit()
    return {"deleted": True}
