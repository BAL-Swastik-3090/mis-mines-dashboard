"""Enter COB Analysis.

A FORM, not an upload: one production date's lab results, typed from the COB
plant's own shift record, so there is nothing to preview -- what is about to
be stored is on screen.

WHY THE SCREEN ASKS /meta FIRST. Which streams exist, and which of them take
FeO and moisture, is held on minehub.cobp_sample_stream rather than in the
form's code. A fourth stream is then an INSERT, and the screen picks it up
without a release. Migration 206 learned the same lesson for equipment stages.

The routes live under /api/cob-entry, not /api/cob, which is the existing
read-only COB panel this does not touch.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import perm
from app.services import cob_entry as svc
from app.services.cob_entry import CobEntryError

router = APIRouter(prefix="/api/cob-entry", tags=["COB Analysis Entry"])

#: Migration 235.
VIEW = "cob.view"
EDIT = "cob.edit"


def _actor(request: Request) -> str:
    """Whoever is signed in. The sheet records who reported a reading, so a
    day stored without an identifiable author is refused rather than filed
    under 'unknown'."""
    return getattr(request.state, "emp_id", None) or ""


def _problem(e: CobEntryError) -> HTTPException:
    return HTTPException(422, detail={"message": "The day was not saved.",
                                      "problems": e.problems})


@router.get("/meta")
def meta(request: Request, db: Session = Depends(get_minehub_db)) -> dict:
    """The form's shape: the shifts, the streams, and what each stream takes."""
    perm.require_any(request, (VIEW, EDIT), "read the COB analysis")
    return svc.meta(db)


@router.get("")
def read_day(request: Request,
             prod_date: date = Query(...),
             db: Session = Depends(get_minehub_db)) -> dict:
    """One production date, as a shift x stream grid."""
    perm.require_any(request, (VIEW, EDIT), "read the COB analysis")
    return svc.day_form(db, prod_date)


@router.post("")
def save_day(request: Request,
             prod_date: date = Query(...),
             body: dict = Body(...),
             db: Session = Depends(get_minehub_db)) -> dict:
    """Store or correct one production date.

    A cell sent wholly blank is REMOVED, which is how a row filed by mistake
    is taken back. Warnings come back with the saved day rather than blocking
    it: an unusual shift is still a shift.
    """
    perm.require(request, EDIT, "file the COB analysis")
    try:
        return svc.save_day(db, prod_date, body.get("cells") or [], _actor(request))
    except CobEntryError as e:
        db.rollback()
        raise _problem(e) from e
