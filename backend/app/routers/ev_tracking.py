"""EV Tracking, reading minehub on Postgres.

MOVED OFF balcorpdb ON 7 DECEMBER 2026. These endpoints read the EV fleet
from minehub.ev_vehicle_master / ev_vehicle_tracking (migrations 084 and 086)
instead of the MySQL pair mines_ev_equipment_master / mines_ev_equipment_tracking.

WHY IT HAD TO MOVE, AND WHY IT WAS INVISIBLE. The upload button on this very
page writes to minehub -- /api/ev/upload, routers/ev_vehicle.py -- while the
overview and history tables below were still reading MySQL. So every upload
landed in a table this screen never looked at. MySQL stopped at 2026-07-08 with
1,154 rows; minehub had 1,247 running to 2026-10-16. Nothing errored. The page
simply showed figures three months stale, under a date picker that offered the
newer dates and returned nothing for them.

PARITY WAS MEASURED BEFORE THE SWITCH, not assumed: all four serials match,
all 1,154 MySQL rows exist in minehub keyed on (serial_no, report_date), and
across the nine figure columns there were ZERO value mismatches. minehub is a
strict superset -- the 93 extra rows are the days MySQL never received. So no
figure on this page changes for any date it could already answer; dates after
8 July stop being blank.

The response shape is unchanged. The JSON key stays `ev_equipment_id` even
though the column behind it is now `ev_vehicle_id`, because the frontend reads
that key and this move is about where the rows come from, not what they are
called on the way out.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import text
from datetime import date, timedelta
from ..minehub_db import get_minehub_db
from ..services.ev_tracking import (get_ev_history_all, get_ev_overview,
                                    get_ev_vehicle_history)

router = APIRouter(prefix="/api/ev-tracking", tags=["Electric Vehicle Tracking"])

#: The newest day the feed holds, for the default 30-day window.
_LATEST = text("SELECT MAX(report_date) FROM minehub.ev_vehicle_tracking")


def _window(db: Session, from_date: date | None, to_date: date | None):
    """The range to answer for, defaulting to the last 30 days of data.

    Anchored on the newest reading rather than on today, so a feed that has
    not been uploaded for a week still opens on rows instead of on a blank
    month. Unchanged in behaviour from the MySQL version; only the table it
    asks has moved.
    """
    if from_date and to_date:
        return from_date, to_date
    row = db.execute(_LATEST).fetchone()
    t_date = row[0] if row and row[0] else date.today()
    return (from_date or (t_date - timedelta(days=30)), to_date or t_date)


@router.get("/overview")
def ev_overview(
    from_date: date = Query(default=None),
    to_date: date = Query(default=None),
    db: Session = Depends(get_minehub_db),
):
    from_date, to_date = _window(db, from_date, to_date)
    # The machine nicknames live in minehub.asset, which is now the SAME
    # session as the readings -- so the registry lookup that used to need a
    # second connection is handed the one already open.
    return get_ev_overview(db, from_date, to_date, db)


@router.get("/history")
def ev_history_all(
    from_date: date = Query(default=None),
    to_date: date = Query(default=None),
    db: Session = Depends(get_minehub_db),
):
    """Every machine's daily rows in one call, for the all-machines view."""
    from_date, to_date = _window(db, from_date, to_date)
    return get_ev_history_all(db, from_date, to_date, db)


@router.get("/vehicle/{ev_equipment_id}/history")
def ev_vehicle_history(
    ev_equipment_id: int,
    from_date: date = Query(default=None),
    to_date: date = Query(default=None),
    db: Session = Depends(get_minehub_db),
):
    from_date, to_date = _window(db, from_date, to_date)
    result = get_ev_vehicle_history(db, ev_equipment_id, from_date, to_date)
    if result is None:
        raise HTTPException(status_code=404, detail="Electric vehicle not found or has no history")
    return result
