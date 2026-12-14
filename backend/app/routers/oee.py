"""OEE and the Lost Cost Matrix.

EVERY ENDPOINT HERE REPORTS COMPLETED DAYS ONLY, and resolves its window
through one helper so none of them can disagree with the rest of the
dashboard — or with each other. See _window below for what went wrong before
it existed.
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from datetime import date

from app.database import get_db
from app.minehub_db import get_minehub_db
from app.schemas.oee import OEEResponse, TipperOEEResponse
import app.services.oee as svc
from app.services.report_window import clamp
from app.services.tipper_oee import get_tipper_oee
from app.services.lcm import (get_lcm, get_lcm_by_equipment,
                              get_loss_structure)
from app.services.lcm_cob import get_cob_lcm

router = APIRouter(prefix="/api/oee", tags=["OEE"])


def _window(from_date: date | None, to_date: date | None) -> tuple[date, date]:
    """The month to date by default, cut back to the days that have ENDED.

    ── WHY THE CLAMP IS HERE AND NOT IN EACH SERVICE ──────────────────────
    These five endpoints describe one window from five angles: machine OEE,
    the tipper fleet, the Lost Cost Matrix, the COB matrix and the KAM loss
    tree. The LCM divides a deviation by the loss hours behind it, so the two
    halves MUST cover the same days — and before this they did not. The plan
    and the SAP actual were taken over the filter's full span while the loss
    hours came from the shift log, which only exists for days that have
    finished. A filter of 1–4 November run on the 4th compared a four-day
    plan against three days of log and reported the result as a rate per
    hour, which the screen then multiplied back out across every loss head.

    Resolving it once, here, means a service cannot be called with a window
    the others were not. Each response echoes the dates it actually used, so
    the screen shows the window it was answered for rather than the one it
    asked for.
    """
    today = date.today()
    fd = from_date or today.replace(day=1)
    td = to_date or today
    return clamp(fd, td, today)


@router.get("", response_model=OEEResponse)
def get_oee(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
):
    from_date, to_date = _window(from_date, to_date)

    # SPREAD, DO NOT NAME THE KEYS. Listing them meant that adding fleet_old
    # and fleet_new to the service and the schema still left this call passing
    # neither, and because both are required the endpoint raised a
    # ValidationError and every table on the screen rendered empty. The service
    # decides what one response carries; this hands it over whole.
    return OEEResponse(from_date=from_date, to_date=to_date,
                       **svc.get_oee_per_machine(db, from_date, to_date))


@router.get("/tippers", response_model=TipperOEEResponse)
def tipper_oee(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
    mh: Session = Depends(get_minehub_db),
):
    """OEE for the tipper fleet, split into old (MAN) and new (PRIMA).

    Two databases: the shift log and the SAP breakdowns are still in the shared
    MySQL, the Technoton engine hours moved to minehub on 17 November 2026.
    """
    from_date, to_date = _window(from_date, to_date)

    # Spread, never name the keys — see get_oee above for what naming them cost.
    return TipperOEEResponse(from_date=from_date, to_date=to_date,
                             **get_tipper_oee(db, mh, from_date, to_date))


@router.get("/lcm")
def lcm(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
):
    """Lost Cost Matrix — loss hours and planned ore/OB loss per loss head."""
    from_date, to_date = _window(from_date, to_date)
    return get_lcm(db, from_date, to_date)


@router.get("/lcm/by-equipment")
def lcm_by_equipment(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
):
    """Equipment Wise Lost Cost Matrix — the same loss heads, one factor per machine.

    Which machines appear comes from the mine's Equipment Excavation Plan
    (which excavator dug ore, which dug OB) and their capacity from the
    Equipment Status Selector. Both are resolved for the day the window opens,
    so this answers one period with one version, exactly as /lcm does.
    """
    from_date, to_date = _window(from_date, to_date)
    return get_lcm_by_equipment(db, from_date, to_date)


@router.get("/lcm/cob")
def lcm_cob(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
):
    """LCM for COB — concentrate deviation attributed to feed volume and recovery."""
    from_date, to_date = _window(from_date, to_date)
    return get_cob_lcm(db, from_date, to_date)


@router.get("/lcm/loss-structure")
def lcm_loss_structure(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
):
    """KAM Wise Loss Structure — the summary, and the loss under seven heads.

    The mine's own layout: ORE and OB plan/actual/variance with the ore
    shortfall valued, the same variance split per excavator, then Chief of
    Mines over seven heads drawn on one line. Production variance is ore only;
    COB Loss appears on Head COB and the Chief alone, and AMIRA's ROM
    Monetary Chromium Loss on Head Mines Operation and the Chief alone.
    """
    from_date, to_date = _window(from_date, to_date)
    return get_loss_structure(db, from_date, to_date)


# The KAM Wise Loss Tree endpoint stood here. The mine replaced that section
# with the KAM Wise Loss Structure on 12 November 2026 and asked for the old
# one to go; /lcm/loss-structure above is its successor and nothing else ever
# called this.
