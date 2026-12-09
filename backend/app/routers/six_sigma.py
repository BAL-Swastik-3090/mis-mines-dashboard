"""Six Sigma Analysis — DMAIC statistics over the platform's own data.

READ-ONLY. Every input comes from a service another screen already shows; see
services/six_sigma.py for which, and for what the sigma figure means.

WHO MAY LOOK. Mapped to the "mis" page in services/auth.py, so the middleware
requires dashboard.mis — the same permission the frontend gates the tab on.
"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.six_sigma import get_six_sigma

router = APIRouter(prefix="/api/six-sigma", tags=["Six Sigma Analysis"])

# The same cap as the quality and plant-output sources this reads.
MAX_SPAN_DAYS = 400


@router.get("")
def six_sigma(
    from_date: date = Query(..., description="First date, inclusive"),
    to_date: date = Query(..., description="Last date, inclusive"),
    plant: str | None = Query(None, max_length=10, description="Plant code for the Cr % charts; default: the plant with most Cr % days"),
    db: Session = Depends(get_db),
) -> dict:
    if to_date < from_date:
        raise HTTPException(422, "to_date is before from_date")
    if (to_date - from_date) > timedelta(days=MAX_SPAN_DAYS):
        raise HTTPException(422, f"range exceeds {MAX_SPAN_DAYS} days")
    # The project portfolio on the Analyze tab is keyed on the same to_date and
    # takes minutes to build cold: start it now, in the background, so it is
    # ready (or nearly) by the time the page asks. Never fails this request.
    try:
        from app.services.six_sigma_projects import get_projects
        get_projects(to_date)
    except Exception:  # noqa: BLE001
        pass
    return get_six_sigma(db, from_date, to_date, plant)


@router.get("/projects")
def six_sigma_projects(
    to_date: date = Query(..., description="Last date of the running month, inclusive"),
    refresh: bool = Query(False, description="Ask BAL-AI again (month figures stay cached)"),
) -> dict:
    """AI-suggested Six Sigma projects with a 12-month trend each.

    Builds in the background: returns {status: "building", done, total} until
    the portfolio is ready, then {status: "ready", projects, ...}. See
    services/six_sigma_projects.py.
    """
    from app.services.six_sigma_projects import get_projects
    return get_projects(to_date, refresh)
