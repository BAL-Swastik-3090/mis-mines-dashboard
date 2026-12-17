"""Enter Hourly Production — the mine's hourly production report as a form.

One day at a time: trips by hour and working point, with the remark and KAM
against each hour. Columns are renamed and added from the sheet; whoever
holds hourly.manage reviews them, corrects their identity and merges
duplicates. Tables in migrations 146-149; the logic in
services/hourly_production.py.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import perm
from app.services import hourly_production as svc
from app.services.hourly_production import HourlyError

router = APIRouter(prefix="/api/hourly-production", tags=["Hourly Production"])

#: Migration 146.
VIEW = "hourly.view"
EDIT = "hourly.edit"
#: Migration 149.
MANAGE = "hourly.manage"


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or ""


def _problem(e: HourlyError, what: str) -> HTTPException:
    return HTTPException(422, detail={"message": f"The {what} was not saved.", "problems": e.problems})


@router.get("")
def read_day(request: Request, report_date: date = Query(...),
             pg: Session = Depends(get_minehub_db)) -> dict:
    """One day: the slots, the working points, what is filed, and the masters
    the add-a-point panel offers."""
    perm.require_any(request, (VIEW, EDIT), "read the hourly production report")
    return svc.day_form(pg, report_date)


@router.post("")
def save_day(request: Request, report_date: date = Query(...), body: dict = Body(...),
             pg: Session = Depends(get_minehub_db)) -> dict:
    """Apply a list of edits. A cell left out is left alone; null clears it."""
    perm.require(request, EDIT, "enter the hourly production report")
    try:
        out = svc.save_day(pg, report_date, body, _actor(request))
        pg.commit()
        return out
    except HourlyError as e:
        pg.rollback()
        raise _problem(e, "day")
    except Exception:
        pg.rollback()
        raise


@router.post("/closed")
def set_closed(request: Request, report_date: date = Query(...), body: dict = Body(...),
               pg: Session = Depends(get_minehub_db)) -> dict:
    """Close a column for the day (not worked), or open it again. Migration 148."""
    perm.require(request, EDIT, "close a column of the hourly production report")
    try:
        out = svc.set_closed(pg, report_date, body, _actor(request))
        pg.commit()
        return out
    except HourlyError as e:
        pg.rollback()
        raise _problem(e, "column change")
    except Exception:
        pg.rollback()
        raise


@router.get("/export")
def export(request: Request, report_date: date = Query(...),
           pg: Session = Depends(get_minehub_db)) -> Response:
    """The day as an Excel workbook: one sheet per material tab, live totals."""
    perm.require_any(request, (VIEW, EDIT), "read the hourly production report")
    from app.services import hourly_production_export as exp
    data, name = exp.build(pg, report_date)
    return Response(content=data,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/points")
def list_points(request: Request, include_inactive: bool = Query(False),
                pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (VIEW, EDIT), "read the hourly production report")
    return {"points": svc.points(pg, None, include_inactive)}


def _write(fn, what: str, pg: Session):
    """Run a change, commit it, and turn its problems into a 422."""
    try:
        out = fn()
        pg.commit()
        return out
    except HourlyError as e:
        pg.rollback()
        raise _problem(e, what)
    except Exception:
        pg.rollback()
        raise


@router.get("/points/suggest")
def suggest(request: Request, q: str = Query(""), report_date: date = Query(...),
            pg: Session = Depends(get_minehub_db)) -> dict:
    """Existing columns like the heading being typed (migration 149)."""
    perm.require_any(request, (VIEW, EDIT), "read the hourly production report")
    return {"suggestions": svc.suggest(pg, q, report_date)}


@router.post("/points")
def add_point(request: Request, report_date: date = Query(...), body: dict = Body(...),
              pg: Session = Depends(get_minehub_db)) -> dict:
    """A new column from this day: area, mRL and material from the portal's lists."""
    perm.require(request, EDIT, "add a column")
    return _write(lambda: svc.add_point(pg, body, _actor(request), report_date), "column", pg)


@router.post("/points/{point_id}/use")
def use_point(request: Request, point_id: int, report_date: date = Query(...),
              pg: Session = Depends(get_minehub_db)) -> dict:
    """Put an existing column on this day's sheet (reopened or brought back)."""
    perm.require(request, EDIT, "add a column")
    return _write(lambda: svc.use_point(pg, point_id, report_date, _actor(request)), "column", pg)


@router.post("/points/{point_id}/rename")
def rename_point(request: Request, point_id: int, report_date: date = Query(...), body: dict = Body(...),
                 pg: Session = Depends(get_minehub_db)) -> dict:
    """The heading reads a new name from this day on; earlier days keep theirs."""
    perm.require(request, EDIT, "rename a column")
    return _write(lambda: svc.rename_point(pg, point_id, report_date, body, _actor(request)), "name", pg)


@router.get("/columns")
def review(request: Request, days: int = Query(svc.REVIEW_DAYS, ge=1, le=366),
           pg: Session = Depends(get_minehub_db)) -> dict:
    """Every column with its identity and use, new ones, and look-alike pairs."""
    perm.require(request, MANAGE, "manage the hourly production columns")
    try:
        return svc.review(pg, days)
    except HourlyError as e:
        raise _problem(e, "review")


@router.patch("/points/{point_id}")
def set_identity(request: Request, point_id: int, body: dict = Body(...),
                 pg: Session = Depends(get_minehub_db)) -> dict:
    """Correct a column's area, mRL or material, or retire / bring it back.
    Never deleted: trips already filed against it keep their column."""
    perm.require(request, MANAGE, "manage the hourly production columns")
    return _write(lambda: svc.set_identity(pg, point_id, body, _actor(request)), "column", pg)


@router.post("/points/{point_id}/merge")
def merge_point(request: Request, point_id: int, body: dict = Body(...),
                pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require(request, MANAGE, "manage the hourly production columns")
    return _write(lambda: svc.merge_point(pg, point_id, body, _actor(request)), "merge", pg)


@router.post("/points/{point_id}/unmerge")
def unmerge_point(request: Request, point_id: int,
                  pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require(request, MANAGE, "manage the hourly production columns")
    return _write(lambda: svc.unmerge_point(pg, point_id, _actor(request)), "undo", pg)


@router.get("/history")
def history(request: Request, report_date: date = Query(...),
            limit: int = Query(300, ge=1, le=2000),
            pg: Session = Depends(get_minehub_db)) -> dict:
    perm.require_any(request, (VIEW, EDIT), "read the hourly production report")
    if limit < 1:
        raise HTTPException(400, "limit must be positive")
    rows = svc.history(pg, report_date, limit)
    return {"count": len(rows), "history": rows}
