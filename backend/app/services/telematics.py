"""What the machines actually did, according to the boxes on them.

Two feeds, both in minehub: one for the MAN tippers, one for everything else.
They have the same shape, so they are read as one.

WHAT A ROW MEANS. Each row is a machine's day: engine time, of which some was
moving and some idling, plus distance and fuel.

WHICH TABLE. The feed carries every reading twice — minute by minute in
technoton_*_utilization, and once a day settled in technoton_*_daily. This
reads the daily table, because a shift board asks what a machine did on a day
and that is the question the daily row answers. The minute stream does not:
its figures accumulate through the day and jitter near midnight as fuel moves
in the tank, so its last row of a day is not the day's answer.

WHICH COLUMN IS THE DAY. report_date, stamped once per day at 23:45:59. NOT
trip_date, which this module selected on until 3 December 2026 and which is
not a day at all -- it is when the row was WRITTEN. MAN11's rows for 8, 9, 10
and 11 November 2026 all carry trip_date of 11 November, because that is the
day the loader filed them; in minehub they all carry 18 November for the same
reason. Asking for `DATE(trip_date) = '2026-11-10'` therefore returned
whichever days happened to be written on the 10th, and the shift board showed
MAN11 as having run 12.1 engine hours on a day it actually ran 16.3.

That also explains, and retires, a caveat this module used to carry. It warned
that a machine-day could have several disagreeing rows and that the latest was
being shown with a count beside it. They were not several readings of one day
-- they were several DAYS sharing one write stamp. Selected on report_date
there is exactly one settled row per machine-day, so `readings` is always 1.
The field is kept so the shape does not change; the MULTIPLE_READINGS finding
that fed on it is gone from operations.py, because its premise was an artefact
of the query, not of the fleet.

WHAT THIS IS NOT. It is not production. The weighbridge records despatch trucks
belonging to transporters, not the mine's own machines, so tonnage does not join
to a deployment through this route. Saying so is better than inventing a join
that looks right and is not.

IDENTITY. The feeds name machines as the telematics box names them — MAN18,
BAL_JCB_3DX/OD04L0327 — which is not what the register calls them. They are
joined through asset_identity, the same mapping the equipment screen fills in.
A machine transmitting under a name nobody has linked is reported as exactly
that, rather than being guessed at by string similarity: MAN18 and MAN-18 are
the same machine, and MAN18 and MAN81 are not, and no amount of fuzzy matching
knows which case it is looking at.
"""
from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

FEEDS = (
    ("minehub.technoton_man_utilization_daily", "MAN"),
    ("minehub.technoton_rest_equipment_utilization_daily", "REST"),
)

# engine_hours and its two siblings are text holding 'H:MM:SS'. The Technoton
# feed sends them as strings and whatever loads them stores them unparsed, so
# every reader parses them the same way. NULLIF guards the empty string, which
# would otherwise raise rather than return NULL.
_HOURS = "EXTRACT(EPOCH FROM NULLIF({col}, '')::interval) / 3600.0"


def readings_for(db: Session, on: date | str) -> dict[str, dict]:
    """Every machine the telematics saw on a day, keyed by the name it uses.

    One query per feed rather than one per machine: this is read for a whole
    shift board at a time, and the database is at the end of a WAN link.

    Takes the minehub session. The day is selected on report_date, which the
    feed stamps once per day at 23:45:59 — a half-open range on the day after,
    never a BETWEEN, so the day's own stamp is not dropped by the time of day.
    """
    day = on.isoformat() if isinstance(on, date) else str(on)[:10]
    out: dict[str, dict] = {}

    for table, feed in FEEDS:
        try:
            rows = db.execute(text(f"""
                SELECT t.vehicle_desc,
                       {_HOURS.format(col='t.engine_hours')}           AS engine_hours,
                       {_HOURS.format(col='t.in_motion_engine_hours')} AS moving_hours,
                       {_HOURS.format(col='t.idling_engine_hours')}    AS idle_hours,
                       t.distance, t.fuel_consumed, t.avg_speed, t.max_speed,
                       t.trip_date                                     AS read_at
                FROM {table} t
                WHERE t.report_date >= CAST(:day AS date)
                  AND t.report_date <  CAST(:day AS date) + 1
            """), {"day": day}).mappings().all()
        except Exception:                      # noqa: BLE001 — a feed being down
            logger.warning("Telematics feed %s unavailable", table, exc_info=True)
            continue

        for r in rows:
            out[r["vehicle_desc"]] = {
                "feed": feed,
                "vehicle_desc": r["vehicle_desc"],
                "engine_hours": float(r["engine_hours"] or 0),
                "moving_hours": float(r["moving_hours"] or 0),
                "idle_hours": float(r["idle_hours"] or 0),
                "distance": float(r["distance"] or 0),
                "fuel_consumed": float(r["fuel_consumed"] or 0),
                "avg_speed": float(r["avg_speed"] or 0),
                "max_speed": float(r["max_speed"] or 0),
                "read_at": r["read_at"],
                # One settled row per machine-day, so always 1. Kept so the
                # shape does not change; see the module docstring.
                "readings": 1,
            }
    return out


def identity_map(db: Session) -> dict[str, int]:
    """Telematics name → asset, as the register has been told.

    Only what somebody has actually linked. An unlinked name stays unlinked
    here, because the point of the mapping is that it was decided by a person.
    """
    rows = db.execute(text("""
        SELECT external_code, asset_id FROM asset_identity
        WHERE system = 'TELEMATICS' AND external_code IS NOT NULL
    """)).mappings().all()
    return {r["external_code"]: r["asset_id"] for r in rows}
