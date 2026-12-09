"""Hourly Production MIS — the dashboard over the Hourly Production form.

READ-ONLY. See services/hourly_mis.py for what is computed and how.

WHO MAY LOOK. Its own permission, dashboard.hourly (migration 151), enforced on
the /api/hourly-mis prefix in main.py: the KAM scorecard rates named people
and the loss is priced in rupees, so it is not opened to everyone who may type
the hourly sheet (hourly.view / hourly.edit).
"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db

router = APIRouter(prefix="/api/hourly-mis", tags=["Hourly Production MIS"])

MAX_SPAN_DAYS = 120


@router.get("")
def hourly_mis(
    from_date: date = Query(..., description="First report date, inclusive"),
    to_date: date = Query(..., description="Last report date, inclusive"),
    tipper_class_id: int | None = Query(None, description="Tipper class whose payload values a lost trip; default: the smallest active class"),
    pg: Session = Depends(get_minehub_db),
) -> dict:
    if to_date < from_date:
        raise HTTPException(422, "to_date is before from_date")
    if (to_date - from_date) > timedelta(days=MAX_SPAN_DAYS):
        raise HTTPException(422, f"range exceeds {MAX_SPAN_DAYS} days")
    from app.database import SessionLocal
    from app.services.hourly_mis import get_dashboard
    # The grade plan that weights the IBM rate is planning data (MySQL).
    if SessionLocal is None:
        return get_dashboard(pg, None, from_date, to_date, tipper_class_id)
    with SessionLocal() as db:
        return get_dashboard(pg, db, from_date, to_date, tipper_class_id)


@router.get("/range")
def hourly_mis_range(pg: Session = Depends(get_minehub_db)) -> dict:
    """First and last report date with anything filed, for the page's default period."""
    from app.services.hourly_mis import data_range
    return data_range(pg)
