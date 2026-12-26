"""Moisture Loss — the royalty, DMF, NMET and freight paid on water.

READ-ONLY and derived end to end: despatch and assay from the SAP feed, the
IBM average sale price and the statutory percentages from minehub, the lane
freight rate from crm. Nothing is entered here and no figure is stored, so a
corrected assay or a revised rate appears on the next read.

WHO MAY LOOK. Superadmin and management only, at the mine's request -- the
figure is a statement about money the company has lost, not a production
number. Enforced by the dashboard.moisture_loss permission from migration
255, through the same middleware mapping every other page uses; the sidebar
entry is the convenience, this is the enforcement.

ONE SESSION, NO MySQL. Every table this reads lives on the same Postgres
engine, so it takes the minehub session and qualifies sap_odata_api and crm.
There is deliberately no Depends(get_db) here -- balcorpdb is being retired
and an unused MySQL dependency is exactly what that retirement trips over.
"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.schemas.moisture_loss import MoistureLossResponse
from app.services.moisture_loss import get_moisture_loss

router = APIRouter(prefix="/api/moisture-loss", tags=["Moisture Loss"])

# A consignment row per despatch date and batch: a year of this is a few
# thousand rows, which the screen pages. The cap matches /api/amira so a
# range accepted beside it does not fail here with a less obvious message.
MAX_SPAN_DAYS = 400


@router.get("", response_model=MoistureLossResponse)
def moisture_loss(
    from_date: date = Query(..., description="First despatch date, inclusive"),
    to_date: date = Query(..., description="Last despatch date, inclusive"),
    db: Session = Depends(get_minehub_db),
) -> MoistureLossResponse:
    if to_date < from_date:
        raise HTTPException(422, "to_date is before from_date")
    if (to_date - from_date) > timedelta(days=MAX_SPAN_DAYS):
        raise HTTPException(422, f"range exceeds {MAX_SPAN_DAYS} days")
    return get_moisture_loss(db, from_date, to_date)
