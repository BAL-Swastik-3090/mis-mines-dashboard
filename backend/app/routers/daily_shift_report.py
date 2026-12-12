"""Daily Shift Report — the mine's shift report as a form.

One shift at a time: each machine's hour meter, location, type of work,
material handled and loss hours, each dumper's meter and trips, and the
shift's remark under the incharge's name. Tables in migration 152; the logic
in services/daily_shift_report.py; the workbook download in
services/daily_shift_report_export.py.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import perm
from app.services import daily_shift_report as svc
from app.services.daily_shift_report import DsrError

router = APIRouter(prefix="/api/daily-shift-report", tags=["Daily Shift Report"])

#: Migration 152.
VIEW = "dsr.view"
EDIT = "dsr.edit"
MANAGE = "dsr.manage"

SHIFT = Query(..., min_length=1, max_length=10, description="Shift code from the shift calendar, e.g. A")


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or ""


def _problem(e: DsrError, what: str) -> HTTPException:
    return HTTPException(422, detail={"message": f"The {what} was not saved.", "problems": e.problems})


def _write(fn, what: str, pg: Session):
    """Run a change, commit it, and turn its problems into a 422."""
    try:
        out = fn()
        pg.commit()
        return out
    except DsrError as e:
        pg.rollback()
        raise _problem(e, what)
    except Exception:
        pg.rollback()
        raise


def _read(fn):
    try:
        return fn()
    except DsrError as e:
        raise HTTPException(422, detail={"message": e.problems[0], "problems": e.problems})


@router.get("/shifts")
def list_shifts(request: Request, report_date: date = Query(...), pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (VIEW, EDIT), "read the daily shift report")
    return {"shifts": svc.shifts(pg, report_date), "ready": svc.ready(pg)}


@router.get("")
def read_shift(request: Request, report_date: date = Query(...), shift: str = SHIFT,
               pg: Session = Depends(get_minehub_db)) -> dict:
    """One shift: the machines and dumpers, what is filed, the previous shift's
    closing meters, and the suggestions the form offers."""
    perm.require_any(request, (VIEW, EDIT), "read the daily shift report")
    return _read(lambda: svc.form(pg, report_date, shift))


@router.post("")
def save_shift(request: Request, report_date: date = Query(...), shift: str = SHIFT,
               body: dict = Body(...), pg: Session = Depends(get_minehub_db)) -> dict:
    """Apply a list of edits. A field left out is left alone; null clears it."""
    perm.require(request, EDIT, "enter the daily shift report")
    return _write(lambda: svc.save(pg, report_date, shift, body, _actor(request)), "shift report", pg)


@router.get("/employees")
def search_employees(request: Request, q: str = Query("", max_length=60),
                     limit: int = Query(20, ge=1, le=50), pg: Session = Depends(get_minehub_db)) -> dict:
    """Names for the Shift Incharge box, from the employee master."""
    perm.require_any(request, (VIEW, EDIT), "read the daily shift report")
    return {"employees": svc.employees(pg, q, _actor(request), limit)}


@router.get("/history")
def history(request: Request, report_date: date = Query(...), shift: str = SHIFT,
            limit: int = Query(300, ge=1, le=2000), pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (VIEW, EDIT), "read the daily shift report")
    rows = _read(lambda: svc.history(pg, report_date, shift, limit))
    return {"count": len(rows), "history": rows}


@router.get("/export")
def export(request: Request, report_date: date = Query(...), shift: str = SHIFT,
           pg: Session = Depends(get_minehub_db)) -> Response:
    """The shift as the mine's workbook (.xlsx), with live formulas."""
    perm.require_any(request, (VIEW, EDIT), "read the daily shift report")
    from app.services import daily_shift_report_export as exp
    data, name = _read(lambda: exp.build(pg, report_date, shift))
    return Response(content=data,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/units")
def list_units(request: Request, include_inactive: bool = Query(True), pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (VIEW, EDIT, MANAGE), "read the daily shift report")
    return _read(lambda: {"units": svc.units(pg, None, None, include_inactive) if svc.ready(pg) else []})


@router.get("/master-machines")
def list_master_machines(request: Request, pg: Session = Depends(get_minehub_db)) -> dict:
    """The Equipment master (Equipment 360): the only machines the sheet may list."""
    perm.require(request, MANAGE, "manage the daily shift report's machine list")
    return _read(lambda: {"machines": svc.master_machines(pg)})


@router.post("/units")
def add_unit(request: Request, body: dict = Body(...), pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require(request, MANAGE, "manage the daily shift report's machine list")
    return _write(lambda: svc.add_unit(pg, body, _actor(request)), "machine", pg)


@router.patch("/units/{unit_id}")
def update_unit(request: Request, unit_id: int, body: dict = Body(...), pg: Session = Depends(get_minehub_db)) -> dict:
    """Rename, reorder, set the shift-log name, or retire / bring back. Never
    deleted: figures already filed against a machine keep it."""
    perm.require(request, MANAGE, "manage the daily shift report's machine list")
    return _write(lambda: svc.update_unit(pg, unit_id, body, _actor(request)), "machine", pg)


@router.get("/locations")
def list_locations(request: Request, include_inactive: bool = Query(True), pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (VIEW, EDIT, MANAGE), "read the daily shift report")
    return {"locations": svc.locations(pg, include_inactive), "ready": svc.has_locations(pg)}


@router.post("/locations")
def add_location(request: Request, body: dict = Body(...), pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require(request, MANAGE, "manage the daily shift report's locations")
    return _write(lambda: svc.add_location(pg, body, _actor(request)), "location", pg)


@router.patch("/locations/{location_id}")
def update_location(request: Request, location_id: int, body: dict = Body(...), pg: Session = Depends(get_minehub_db)) -> dict:
    """Rename, reorder, retire / bring back. Never deleted."""
    perm.require(request, MANAGE, "manage the daily shift report's locations")
    return _write(lambda: svc.update_location(pg, location_id, body, _actor(request)), "location", pg)


@router.patch("/fixed-remark")
def update_fixed_remark(request: Request, body: dict = Body(...), pg: Session = Depends(get_minehub_db)) -> dict:
    """The REMARKS:- line printed under every shift (migration 162)."""
    perm.require(request, MANAGE, "change the daily shift report's remark")
    return _write(lambda: svc.set_fixed_remark(pg, body, _actor(request)), "remark", pg)
