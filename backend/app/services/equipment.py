"""
Equipment Utilization service.

Sensor tables store a ~60-second cumulative snapshot per vehicle per day.
Strategy: grab the LAST snapshot of each (vehicle, day) — it holds the
full day's cumulative total — then SUM those across the date range.

Name mapping
────────────
Excavators
  Sensor  : "BAL_Z AXIS 450-1(Excavator)"
  SAP     : "EX- 1 (EXCAVATOR)"
  Display : "ZAXIS-450-1"
  Rule    : number after the LAST '-' = SAP excavator number

Tippers
  Sensor  : "MAN55"
  SAP     : "MAN-55"
  Rule    : insert '-' after 'MAN'
  Exclude : "MAN_Diesel Tanker"

Availability formula
────────────────────
  total_possible_hours = days_in_range × 24
  AVAIL% = (1 − BD_hours / total_possible_hours) × 100
  clamped to [0, 100]

MTTR / MTBF  (both date-filter dependent)
──────────────────────────────────────────
  Calendar Hours = (to_date − from_date + 1) × 24  [follows the date filter]
  B/D Hours      = SUM(BREAKDOWN_DURAION) for CLOSED breakdowns in period
                   (closed = BREAKDOWN_DURAION > 0, i.e. SAP has posted an end time)

  MTTR = B/D Hours  ÷  No. of closed breakdowns in period
  MTBF = (Calendar Hours − B/D Hours)  ÷  No. of breakdowns started in period

  Fleet MTTR = total fleet B/D hrs  ÷  total fleet closed breakdown count
  Fleet MTBF = (machines_with_bd × Calendar Hours − total B/D hrs) ÷ total breakdown count
"""
from datetime import date, timedelta
from sqlalchemy.orm import Session

from app.services import breakdown as bd
from app.services import shift_log
from sqlalchemy import text


# ── Excavator map: sensor name → (SAP name, display name) ─────
EXCAVATOR_MAP: dict[str, tuple[str, str]] = {
    "BAL_Z AXIS 450-1(Excavator)":   ("EX-1 (EXCAVATOR)",  "ZAXIS-450-1"),
    "BAL_Z AXIS 470-2(Excavator)":   ("EX-2 (EXCAVATOR)",  "ZAXIS-470-2"),
    "BAL_Z AXIS 370 -4(Excavator)":  ("EX- 4 (EXCAVATOR)", "ZAXIS-370-4"),
    "BAL_Z AXIS 370 -5(Excavator)":  ("EX- 5 (EXCAVATOR)", "ZAXIS-370-5"),
    "BAL_Z AXIS 370-6(Excavator)":   ("EX- 6 (EXCAVATOR)", "ZAXIS-370-6"),
    "BAL_Z AXIS 470 -7(Excavator)":  ("EX- 7 (EXCAVATOR)", "ZAXIS-470-7"),
    "BAL_Z AXIS 220 -08(Excavator)": ("EX- 8 (EXCAVATOR)", "ZAXIS-220-8"),
}

EXC_DISPLAY_ORDER = [v[1] for v in EXCAVATOR_MAP.values()]


def _f(v) -> float:
    return float(v or 0)


def _tipper_sap_name(vehicle_desc: str) -> str:
    if vehicle_desc.startswith("MAN") and vehicle_desc[3:].isdigit():
        return f"MAN-{vehicle_desc[3:]} (TIPPER)"
    return vehicle_desc


def _calc_metrics(
    bd_hours: float, eng_hours: float, from_date: date, to_date: date
) -> dict:
    days      = (to_date - from_date).days + 1
    avail_hrs = days * 24.0
    if avail_hrs <= 0:
        return {"avail_pct": None, "util_pct": None}

    available_hrs = max(0.0, avail_hrs - bd_hours)
    avail_pct     = round((available_hrs / avail_hrs) * 100, 1)
    util_pct      = (
        round(min(100.0, (eng_hours / available_hrs) * 100), 1)
        if available_hrs > 0 else None
    )
    return {"avail_pct": avail_pct, "util_pct": util_pct}


# ── Core snapshot queries ──────────────────────────────────────

# report_date on BOTH Technoton tables is a DATETIME, not a DATE — every row is
# stamped at 23:45:59. `report_date BETWEEN :f AND :t` therefore compares against
# midnight on the closing day and SILENTLY DROPS IT: an Aug 1-31 range returned 30
# days and lost 29.7 excavator engine-hours sitting on the 31st.
#
# Half-open [f, t+1) is the fix, and it stays index-friendly — DATE(report_date)
# would work too but would prevent any index on the column from ever being used.
# fuel_management.py already filters this way; equipment and insights did not.
def _day_after(d: date) -> date:
    return d + timedelta(days=1)


# ── The Technoton feed, which lives in minehub ─────────────────────────────
# It moved from the shared MySQL on 17 November 2026 and the MySQL copy froze
# at that date. Every function below that reads it takes `mh`, the minehub
# session, alongside `db` — the breakdowns, the shift log and the trip counts
# are still MySQL, and the same handler needs both.
#
# TWO THINGS CHANGED IN THE PORTED QUERIES, BOTH FOR THE SAME REASON.
#
#   The `MAX(tripDate)` self-join is gone. It existed to pick one row out of
#   the many the minute feed writes per machine-day. These read the *_daily
#   tables, whose primary key is (report_date, vehicle_desc) — one settled row
#   per machine-day — so the join had nothing left to choose between.
#
#   engine_hours is text holding 'H:MM:SS' in both databases; TIME_TO_SEC has
#   no Postgres equivalent, so it is parsed as an interval. NULLIF guards the
#   empty string, which would raise rather than return NULL.
_EXC_DAILY = "minehub.technoton_rest_equipment_utilization_daily"
_MAN_DAILY = "minehub.technoton_man_utilization_daily"
_HOURS = "EXTRACT(EPOCH FROM NULLIF({col}, '')::interval) / 3600.0"


def _last_snap_excavator(mh: Session, from_date: date, to_date: date) -> list:
    sql = text(f"""
        SELECT t.vehicle_desc,
               ROUND(SUM({_HOURS.format(col='t.engine_hours')})::numeric, 2)
                                                             AS eng_hr_mtd,
               ROUND(SUM(t.fuel_consumed)::numeric, 2)       AS fuel_mtd
        FROM   {_EXC_DAILY} t
        WHERE  t.report_date >= :f AND t.report_date < :t_next
          AND  t.vehicle_desc LIKE '%Z AXIS%'
        GROUP BY t.vehicle_desc
        ORDER BY eng_hr_mtd DESC
    """)
    return mh.execute(sql, {"f": from_date, "t_next": _day_after(to_date)}).fetchall()


def _last_snap_tipper(mh: Session, from_date: date, to_date: date) -> list:
    sql = text(f"""
        SELECT t.vehicle_desc,
               ROUND(SUM({_HOURS.format(col='t.engine_hours')})::numeric, 2)
                                                             AS eng_hr_mtd,
               ROUND(SUM(t.fuel_consumed)::numeric, 2)       AS fuel_mtd,
               ROUND(SUM(t.distance)::numeric,      2)       AS dist_mtd
        FROM   {_MAN_DAILY} t
        WHERE  t.report_date >= :f AND t.report_date < :t_next
          AND  t.vehicle_desc LIKE 'MAN%'
          AND  t.vehicle_desc != 'MAN_Diesel Tanker'
        GROUP BY t.vehicle_desc
        ORDER BY eng_hr_mtd DESC
    """)
    return mh.execute(sql, {"f": from_date, "t_next": _day_after(to_date)}).fetchall()


def _get_bd_hours(
    db: Session, from_date: date, to_date: date, sap_names: list[str]
) -> dict[str, dict]:
    """SAP breakdown hours + counts for a given list of machine names.

    Hours are merged per machine and selected by OVERLAP with the window —
    see services/breakdown.py. A fault still open from last month contributes
    the hours that fall inside THIS window and resets at its start, and a
    machine carrying several open notifications is down once rather than once
    per fault.

    Returns {machine_name: {"hours", "count", "count_start", "count_closed",
    "count_open"}}
    """
    if not sap_names:
        return {}
    ph = ", ".join(f":n{i}" for i in range(len(sap_names)))
    bind: dict = {"plant": "1200", "wc": "MINEAUTO", "ntype": "M2"}
    bind |= {f"n{i}": n for i, n in enumerate(sap_names)}
    where = ("MAINTENANCE_PLANT = :plant AND MAIN_WORK_CENTER = :wc"
             " AND NOTIFICATION_TYPE = :ntype"
             f" AND DESC_TECH_OBJECT IN ({ph})")
    return _bd_merge(db, from_date, to_date, where, bind)


def _bd_merge(db: Session, from_date: date, to_date: date,
              where: str, bind: dict) -> dict[str, dict]:
    """Shared tail of the two summaries: merged hours beside their counts."""
    hours = bd.hours_by(db, key="DESC_TECH_OBJECT", from_date=from_date,
                        to_date=to_date, where=where, bind=bind)
    counts = bd.counts_by(db, key="DESC_TECH_OBJECT", from_date=from_date,
                          to_date=to_date, where=where, bind=bind)
    return {
        name: {
            "hours":        round(hours.get(name, 0.0), 2),
            "count":        c["events"],
            # count_start was COUNT(*) over rows with a malfunction start, which
            # the overlap filter already requires, so the two are the same
            # number and both are kept for the callers that read each.
            "count_start":  c["events"],
            "count_closed": c["closed"],
            "count_open":   c["open"],
        }
        for name, c in counts.items()
    }


def _get_tipper_bd_hours(
    db: Session, from_date: date, to_date: date
) -> dict[str, dict]:
    """SAP breakdown hours + counts for ALL MAN tippers, merged per tipper."""
    return _bd_merge(
        db, from_date, to_date,
        ("MAINTENANCE_PLANT = :plant AND MAIN_WORK_CENTER = :wc"
         " AND NOTIFICATION_TYPE = :ntype AND DESC_TECH_OBJECT LIKE 'MAN-%'"),
        {"plant": "1200", "wc": "MINEAUTO", "ntype": "M2"})


def get_breakdown_details(
    db: Session, machine_sap_name: str, from_date: date, to_date: date
) -> list[dict]:
    """Return individual breakdown events for a machine in the date range.

    Column names matter here — the SAP export table has NOTIFICATION and
    DESCRIPTION, not NOTIFICATION_NO / SHORT_TEXT. Date and clock time are also
    stored in separate columns, so they are recombined into a real timestamp;
    passing the bare date made every event render at 00:00 (05:30 IST).

    Deliberately no try/except fallback: a mistyped column should surface as an
    error rather than quietly degrade into blank notification numbers and
    'Not specified' reasons.
    """
    # One row per notification RAISED in the window, each clipped to it —
    # services/breakdown.py, the same selection as the summary figure this
    # list opens from. This is a LIST, so overlapping notifications are
    # shown separately and their hours can add up to more than the machine's
    # merged downtime in the summary above. That is right for a list of faults
    # and wrong for a total, which is why the total is never built from here.
    rows = bd.event_rows(
        db, from_date=from_date, to_date=to_date,
        where=("MAINTENANCE_PLANT = '1200' AND MAIN_WORK_CENTER = 'MINEAUTO'"
               " AND NOTIFICATION_TYPE = 'M2' AND DESC_TECH_OBJECT = :machine"),
        bind={"machine": machine_sap_name},
        extra=("NOTIFICATION AS notification_no", "DESCRIPTION AS reason"),
    )

    def _iso(v):
        if v is None:
            return None
        return v.isoformat() if hasattr(v, "isoformat") else str(v)

    return [
        {
            # SAP pads notification numbers to 12 chars — strip for display
            "notification_no": str(r["notification_no"] or "").lstrip("0") or None,
            "start":  _iso(r["start_at"]),
            "end":    _iso(r["end_at"]),
            "bd_hrs": r["hours"],
            # Still running: the hours above are counted to the window's end
            # and will be larger next time this is opened.
            "is_open": r["is_open"],
            "reason": (str(r["reason"] or "").strip() or None),
        }
        for r in rows
    ]


# ── Public service functions ───────────────────────────────────

# How long a machine may legitimately sit idle before silence stops meaning
# "parked" and starts meaning "the sensor is not working". A fortnight is well
# past any normal stand-down and well short of the months these boxes have
# actually been dead.
SENSOR_GRACE_DAYS = 14

_SENSOR_ALIVE_SQL = text(f"""
    SELECT vehicle_desc,
           MAX(CASE WHEN {_HOURS.format(col='engine_hours')} > 0
                    THEN report_date::date END) AS last_run,
           MAX(CASE WHEN fuel_consumed <> 0 OR final_fuel_level > 0
                    THEN report_date::date END) AS last_fuel
      FROM {_EXC_DAILY}
     WHERE vehicle_desc LIKE '%Z AXIS%'
     GROUP BY vehicle_desc
""")


def _sensor_health(mh: Session) -> dict:
    """Last day each machine reported running hours, and last day it reported fuel.

    JUDGED ON THE CHANNEL THE COLUMN DEPENDS ON. Running Hours comes from
    engine_hours, so that is what decides whether this row has a reading --
    ZAXIS-370-4 still reports its tank (289.8 L, with a 5.4 L fill on
    7 October) while its engine-hours channel has read zero since 24 September.
    The box is alive and one input is not, so trusting "the box said something"
    would have shown 0.00 running hours as though the machine had been measured
    and found idle.

    The fuel date is kept because it separates a dead box from a dead wire, and
    those are different repair jobs.

    Not limited to the chosen range, on purpose: "is this sensor working" cannot
    be answered from one quiet week, but "last reported on 24 September" can be
    answered from any range at all.
    """
    return {r.vehicle_desc: {"last_run": r.last_run, "last_fuel": r.last_fuel}
            for r in mh.execute(_SENSOR_ALIVE_SQL).fetchall()}


_SENSOR_ALIVE_TIPPER_SQL = text(f"""
    SELECT vehicle_desc,
           MAX(CASE WHEN {_HOURS.format(col='engine_hours')} > 0
                    THEN report_date::date END) AS last_run
      FROM {_MAN_DAILY}
     WHERE vehicle_desc LIKE 'MAN%'
     GROUP BY vehicle_desc
""")


def _sensor_health_tipper(mh: Session) -> dict:
    """Last day each tipper reported running hours, over its whole history.

    Same question and same answer as the excavator version, against the other
    feed. It is worth asking here too: of 28 tippers, eight have reported
    nothing on any channel for months -- MAN12 and MAN41 never once since the
    feed began -- while three more (MAN49, MAN52, MAN80) drive every day with a
    dead fuel probe. Without this the first group arrive as 0.00 running hours
    and are read as trucks nobody dispatched.
    """
    return {r.vehicle_desc: r.last_run
            for r in mh.execute(_SENSOR_ALIVE_TIPPER_SQL).fetchall()}


def get_excavator_summary(db: Session, mh: Session,
                          from_date: date, to_date: date) -> dict:
    # `db` is the shared MySQL, for breakdowns; `mh` is minehub, for the
    # Technoton feed. One screen, two databases, until balcorpdb is retired.
    sensor_rows = _last_snap_excavator(mh, from_date, to_date)
    found = {r.vehicle_desc: _f(r.eng_hr_mtd) for r in sensor_rows}
    health = _sensor_health(mh)

    all_entries = [
        (vdesc, *EXCAVATOR_MAP[vdesc], found.get(vdesc, 0.0))
        for vdesc in EXCAVATOR_MAP
    ]
    sap_names  = [e[1] for e in all_entries]
    bd_map     = _get_bd_hours(db, from_date, to_date, sap_names)

    days       = (to_date - from_date).days + 1
    period_hrs = days * 24.0

    machines = []
    for vdesc, sap_name, display_name, eng_hr in all_entries:
        bd_entry        = bd_map.get(sap_name, {"hours": 0.0, "count": 0, "count_start": 0, "count_closed": 0})
        bd_hr           = min(bd_entry["hours"], period_hrs)
        bd_count        = bd_entry["count"]
        bd_count_start  = bd_entry["count_start"]
        bd_count_closed = bd_entry["count_closed"]
        metrics         = _calc_metrics(bd_hr, eng_hr, from_date, to_date)
        h               = health.get(vdesc) or {}
        last_real       = h.get("last_run")
        # MTTR = B/D Hours ÷ No. of closed breakdowns (only when SAP has posted end time)
        mttr = round(bd_hr / bd_count_closed, 1) if bd_count_closed > 0 else None
        # MTBF = (Calendar Hours − B/D Hours) ÷ No. of breakdowns started in period
        mtbf = round((period_hrs - bd_hr) / bd_count_start, 1) if bd_count_start > 0 else None
        machines.append({
            "vehicle_desc":   vdesc,
            "display_name":   display_name,
            "sap_name":       sap_name,
            "eng_hr_mtd":     eng_hr,
            "bd_hr":          bd_hr,
            "bd_count":       bd_count,
            "bd_count_start": bd_count_start,
            "avail_pct":      metrics["avail_pct"],
            "util_pct":       metrics["util_pct"],
            "mttr":           mttr,
            "mtbf":           mtbf,
            # Running hours inside the window is proof enough. Outside it, the
            # machine may simply have been parked, so silence only counts as a
            # fault once it has run past the grace period.
            # Counted back from the END of the window: the question is whether
            # this sensor was working recently as of the period being read, and
            # a box that fell silent mid-period has not been.
            "sensor_ok":        bool(
                last_real and last_real >= to_date - timedelta(days=SENSOR_GRACE_DAYS)),
            "sensor_last_seen": last_real,
        })

    machines.sort(key=lambda x: (-x["eng_hr_mtd"], x["display_name"]))

    total_bd_hrs          = sum(m["bd_hr"] for m in machines)
    total_bd_count_start  = sum(m["bd_count_start"]  for m in machines)
    total_bd_count_closed = sum(
        bd_map.get(m["sap_name"], {"count_closed": 0})["count_closed"] for m in machines
    )
    n_with_bd    = sum(1 for m in machines if m["bd_count_start"] > 0)
    # Fleet MTTR = total closed B/D hrs ÷ total closed count
    fleet_mttr   = round(total_bd_hrs / total_bd_count_closed, 1) if total_bd_count_closed > 0 else None
    # Fleet MTBF = (machines_with_bd × Calendar Hrs − total B/D hrs) ÷ total breakdown count
    fleet_mtbf   = round(
        (n_with_bd * period_hrs - total_bd_hrs) / total_bd_count_start, 1
    ) if total_bd_count_start > 0 else None
    total_bd_count = total_bd_count_start

    return {
        "from_date":      from_date,
        "to_date":        to_date,
        "machines":       machines,
        "total_eng_hr":   round(sum(m["eng_hr_mtd"] for m in machines), 2),
        "total_bd_hr":    round(total_bd_hrs, 2),
        "active_count":   sum(1 for m in machines if m["eng_hr_mtd"] > 0),
        "total_count":    len(machines),
        "total_bd_count": total_bd_count,
        "fleet_mttr":     fleet_mttr,
        "fleet_mtbf":     fleet_mtbf,
    }


def get_excavator_trend(mh: Session, from_date: date, to_date: date) -> dict:
    # Grouped on report_date::date, not on report_date itself. MySQL's
    # report_date was one stamp per machine-day so grouping on the raw column
    # worked there; keeping it would be right here too, but the date is what
    # this chart's x-axis is and saying so costs nothing.
    sql = text(f"""
        SELECT t.vehicle_desc,
               t.report_date::date AS dt,
               ROUND(SUM({_HOURS.format(col='t.engine_hours')})::numeric, 2) AS eng_hr
        FROM   {_EXC_DAILY} t
        WHERE  t.report_date >= :f AND t.report_date < :t_next
          AND  t.vehicle_desc LIKE '%Z AXIS%'
        GROUP BY t.vehicle_desc, t.report_date::date
        ORDER BY t.report_date::date, t.vehicle_desc
    """)
    rows = mh.execute(sql, {"f": from_date, "t_next": _day_after(to_date)}).fetchall()

    pivot: dict[str, dict[date, float]] = {}
    date_set: set[date] = set()
    for r in rows:
        if r.vehicle_desc not in EXCAVATOR_MAP:
            continue
        _, display = EXCAVATOR_MAP[r.vehicle_desc]
        pivot.setdefault(display, {})[r.dt] = _f(r.eng_hr)
        date_set.add(r.dt)

    all_dates    = sorted(date_set)
    active_names = [n for n in EXC_DISPLAY_ORDER if n in pivot
                    and any(v > 0 for v in pivot[n].values())]

    return {
        "from_date":     from_date,
        "to_date":       to_date,
        "machine_names": active_names,
        # str() on a datetime yields '2026-08-01 23:45:59', which the frontend
        # cannot parse into a day number — it rendered every tick as "DNaN".
        # Emit an ISO date regardless of whether the driver hands back a date or
        # a datetime.
        "dates":         [(d.date() if hasattr(d, "date") else d).isoformat()
                          for d in all_dates],
        "series": {
            name: [pivot[name].get(d) for d in all_dates]
            for name in active_names
        },
    }


def get_excavator_fuel(mh: Session, from_date: date, to_date: date) -> dict:
    """Excavator fuel consumption from the sensor feed in minehub."""
    sensor_rows = _last_snap_excavator(mh, from_date, to_date)

    machines = []
    for r in sensor_rows:
        eng  = _f(r.eng_hr_mtd)
        fuel = _f(r.fuel_mtd)
        lph  = round(fuel / eng, 2) if eng > 0 else None
        # Map sensor name → display name
        display = EXCAVATOR_MAP.get(r.vehicle_desc, (r.vehicle_desc, r.vehicle_desc))[1]
        machines.append({
            "vehicle_desc": display,
            "eng_hr_mtd":   eng,
            "fuel_mtd":     fuel,
            "lph_avg":      lph,
        })

    # Only machines with fuel data
    machines.sort(key=lambda x: -(x["fuel_mtd"]))
    reporting  = [m for m in machines if m["lph_avg"] is not None]
    avg_lph    = round(sum(m["lph_avg"] for m in reporting) / len(reporting), 2) if reporting else None
    total_fuel = round(sum(m["fuel_mtd"] for m in machines), 1)

    return {
        "from_date":   from_date,
        "to_date":     to_date,
        "machines":    machines,
        "avg_lph":     avg_lph,
        "fleet_count": len(reporting),
        "oem_lph":     25.0,
        "total_fuel":  total_fuel,
    }


def get_tipper_summary(db: Session, mh: Session,
                       from_date: date, to_date: date) -> dict:
    # `db` is MySQL, for breakdowns; `mh` is minehub, for the sensor feed.
    sensor_rows    = _last_snap_tipper(mh, from_date, to_date)
    sensor_by_sap: dict[str, dict] = {}
    for r in sensor_rows:
        sap = _tipper_sap_name(r.vehicle_desc)
        sensor_by_sap[sap] = {
            "vehicle_desc": r.vehicle_desc,
            "eng_hr": _f(r.eng_hr_mtd),
        }

    bd_map        = _get_tipper_bd_hours(db, from_date, to_date)
    all_sap_names = set(sensor_by_sap) | set(bd_map)
    health        = _sensor_health_tipper(mh)

    days       = (to_date - from_date).days + 1
    period_hrs = days * 24.0

    machines = []
    for sap_name in all_sap_names:
        eng_hr          = sensor_by_sap.get(sap_name, {}).get("eng_hr", 0.0)
        bd_entry        = bd_map.get(sap_name, {"hours": 0.0, "count": 0, "count_start": 0, "count_closed": 0})
        bd_hr           = min(bd_entry["hours"], period_hrs)
        bd_count        = bd_entry["count"]
        bd_count_start  = bd_entry["count_start"]
        bd_count_closed = bd_entry["count_closed"]

        if sap_name in sensor_by_sap:
            vdesc = sensor_by_sap[sap_name]["vehicle_desc"]
        else:
            vdesc = sap_name.replace(" (TIPPER)", "").replace("-", "", 1)

        last_real = health.get(vdesc)

        has_data = eng_hr > 0 or bd_hr > 0
        if has_data:
            metrics = _calc_metrics(bd_hr, eng_hr, from_date, to_date)
        else:
            metrics = {"avail_pct": None, "util_pct": None}

        # MTTR = B/D Hours ÷ No. of closed breakdowns
        mttr = round(bd_hr / bd_count_closed, 1) if bd_count_closed > 0 else None
        # MTBF = (Calendar Hours − B/D Hours) ÷ No. of breakdowns started in period
        mtbf = round((period_hrs - bd_hr) / bd_count_start, 1) if bd_count_start > 0 else None
        machines.append({
            "vehicle_desc":   vdesc,
            "sap_name":       sap_name,
            "eng_hr_mtd":     eng_hr,
            "bd_hr":          bd_hr,
            "bd_count":       bd_count,
            "bd_count_start": bd_count_start,
            "avail_pct":      metrics["avail_pct"],
            "util_pct":       metrics["util_pct"],
            "mttr":           mttr,
            "mtbf":           mtbf,
            # Silence counts as a fault only after the grace period, measured
            # back from the end of the window being read.
            "sensor_ok":        bool(
                last_real and last_real >= to_date - timedelta(days=SENSOR_GRACE_DAYS)),
            "sensor_last_seen": last_real,
        })

    machines.sort(key=lambda x: (-x["eng_hr_mtd"], x["vehicle_desc"]))

    total_bd_hrs          = sum(m["bd_hr"] for m in machines)
    total_bd_count_start  = sum(m["bd_count_start"] for m in machines)
    total_bd_count_closed = sum(
        bd_map.get(m["sap_name"], {"count_closed": 0})["count_closed"] for m in machines
    )
    n_with_bd    = sum(1 for m in machines if m["bd_count_start"] > 0)
    fleet_mttr   = round(total_bd_hrs / total_bd_count_closed, 1) if total_bd_count_closed > 0 else None
    fleet_mtbf   = round(
        (n_with_bd * period_hrs - total_bd_hrs) / total_bd_count_start, 1
    ) if total_bd_count_start > 0 else None
    total_bd_count = total_bd_count_start

    return {
        "from_date":      from_date,
        "to_date":        to_date,
        "machines":       machines,
        "total_eng_hr":   round(sum(m["eng_hr_mtd"] for m in machines), 2),
        "total_bd_hr":    round(total_bd_hrs, 2),
        "active_count":   sum(1 for m in machines if m["eng_hr_mtd"] > 0),
        "total_count":    len(machines),
        "total_bd_count": total_bd_count,
        "fleet_mttr":     fleet_mttr,
        "fleet_mtbf":     fleet_mtbf,
    }


def get_tipper_fuel(mh: Session, from_date: date, to_date: date) -> dict:
    sensor_rows = _last_snap_tipper(mh, from_date, to_date)

    machines = []
    for r in sensor_rows:
        eng   = _f(r.eng_hr_mtd)
        fuel  = _f(r.fuel_mtd)
        dist  = _f(r.dist_mtd)
        lph   = round(fuel / eng,  2) if eng  > 0 else None
        kmpl  = round(dist / fuel, 3) if fuel > 0 else None
        machines.append({
            "vehicle_desc": r.vehicle_desc,
            "eng_hr_mtd":   eng,
            "fuel_mtd":     fuel,
            "dist_mtd":     dist,
            "lph_avg":      lph,
            "kmpl_avg":     kmpl,
        })

    reporting = [m for m in machines if m["lph_avg"] is not None]
    avg_lph   = round(sum(m["lph_avg"] for m in reporting) / len(reporting), 2) if reporting else None
    tot_fuel  = sum(m["fuel_mtd"] for m in machines)
    tot_dist  = sum(m["dist_mtd"] for m in machines)
    avg_kmpl  = round(tot_dist / tot_fuel, 3) if tot_fuel > 0 else None

    return {
        "from_date":   from_date,
        "to_date":     to_date,
        "machines":    machines,
        "avg_lph":     avg_lph,
        "avg_kmpl":    avg_kmpl,
        "fleet_count": len(reporting),
        "oem_lph":     8.0,
    }


# ── Dumper-wise trip count ────────────────────────────────────────────────────
# Own dumper fleet is MAN and PRIMA only. TATA HYVA vehicles appear in the same
# table with registration numbers and are deliberately excluded per the mine.
DUMPER_PREFIXES = ("MAN-", "PRIMA-")

# The seven material columns in mines_tipper_details hold TRIP COUNTS, not
# tonnage — small per-shift integers. Order here is the display order.
TRIP_COLUMNS: list[tuple[str, str]] = [
    ("ore_quantity",  "Ore"),
    ("lg_quantity",   "LG"),
    ("ob_quantity",   "OB"),
    ("silt_quantity", "Silt"),
    ("boulder",       "Boulder"),
    ("tailing",       "Tailing"),
    ("feed_to_cobp",  "COB Feed"),
]


def _dumper_name_filter(alias: str = "") -> str:
    """MAN / PRIMA match on the TRIMMED, UPPER-CASED name.

    One value is stored as 'MAN-53 ' with a trailing space. Verified that no
    dumper has two spelling variants, so trimming merges rather than splits.

    Rows whose name contains a comma are excluded. Before July 2026 the column
    held a CSV list of machines sharing one shift row — e.g.
    'MAN-43,49,52,53,58,57,56,55,66,67,69,71,77,81'. That row's trip count
    belongs to fourteen dumpers jointly and cannot be attributed to any one of
    them: splitting it would invent per-machine detail, and counting it against
    each would multiply the total. Those rows are therefore left out and
    reported separately, so the gap is visible rather than silent.
    """
    col = f"UPPER(TRIM({alias}equipment_name))"
    like = " OR ".join(f"{col} LIKE '{p}%'" for p in DUMPER_PREFIXES)
    return f"({like}) AND {alias}equipment_name NOT LIKE '%,%'"


def _is_dumper(name: str) -> bool:
    """_dumper_name_filter's rule, for a name already trimmed and upper-cased."""
    return "," not in name and name.startswith(DUMPER_PREFIXES)


def _dumper_period_old(db: Session, fd: date, td: date) -> dict[str, dict]:
    """Period trips per dumper from the OLD table, keyed on the normalised name."""
    sums = ", ".join(
        f"COALESCE(SUM(CAST(NULLIF(TRIM(`{col}`),'') AS DECIMAL(14,2))), 0) AS c_{col}"
        for col, _ in TRIP_COLUMNS
    )
    return {
        r.name: dict(r._mapping) for r in db.execute(text(f"""
            SELECT UPPER(TRIM(equipment_name)) AS name, {sums},
                   COUNT(*) AS shift_rows,
                   COUNT(DISTINCT Prod_date) AS active_days
            FROM   mines_tipper_details
            WHERE  ({_dumper_name_filter()})
              AND  Prod_date BETWEEN :fd AND :td
            GROUP BY UPPER(TRIM(equipment_name))
        """), {"fd": fd, "td": td}).fetchall()
    }


def _dumper_period_new(pg: Session, fd: date, td: date) -> dict[str, dict]:
    """The same, from the Daily Shift Report, in the same shape."""
    return {name: {"name": name,
                   **{f"c_{col}": v["cols"][col] for col, _ in TRIP_COLUMNS},
                   "shift_rows": v["shift_rows"], "active_days": len(v["days"])}
            for name, v in shift_log.unit_trip_sums(pg, fd, td).items()
            if _is_dumper(name)}


def _dumper_period_merge(a: dict, b: dict) -> dict:
    """The two parts never share a day, so every figure, days included, adds."""
    out = {k: dict(v) for k, v in a.items()}
    for k, v in b.items():
        o = out.get(k)
        if o is None:
            out[k] = dict(v)
            continue
        for f in v:
            if f != "name":
                o[f] = (o[f] or 0) + (v[f] or 0)
    return out


def _dumper_roster(db: Session) -> list[str]:
    """Every dumper ever logged: the old table before the Daily Shift
    Report's first day, the Daily Shift Report from it on."""
    def old(before: date | None) -> list[str]:
        cond = "AND Prod_date < :cut" if before else ""
        return [r.name for r in db.execute(text(f"""
            SELECT DISTINCT UPPER(TRIM(equipment_name)) AS name
            FROM   mines_tipper_details
            WHERE  ({_dumper_name_filter()}) {cond}
        """), {"cut": before} if before else {}).fetchall()]
    try:
        with shift_log.session() as pg:
            if pg is None:
                raise RuntimeError("minehub is not configured")
            cut = shift_log.cutover(pg)
            new = [n for n in shift_log.logged_keys(pg) if _is_dumper(n)] if cut else []
    except Exception:                                    # noqa: BLE001
        shift_log.logger.warning("shift log: dumper roster from mines_tipper_details only",
                                 exc_info=True)
        return old(None)
    return sorted(set(old(cut)) | set(new))


def get_dumper_trips(db: Session, from_date: date, to_date: date) -> dict:
    """Trip count per dumper, broken down by material.

    Every dumper ever seen in the table is listed, so one that did no work in
    the period reads 0 rather than disappearing — the mine asked for the full
    roster, and a vanished row is easy to miss.
    """
    # THE SHIFT LOG IS THE DAILY SHIFT REPORT, and the old table only for the
    # days before it (services/shift_log.py) -- period, roster and the CSV
    # shortfall all follow that one rule.
    period = shift_log.answer(
        from_date, to_date,
        old=lambda a, b: _dumper_period_old(db, a, b),
        new=_dumper_period_new,
        merge=_dumper_period_merge)

    # Full roster, independent of the period: every dumper either source ever
    # logged, the old table up to the Daily Shift Report's first day.
    roster = _dumper_roster(db)

    rows = []
    for name in roster:
        p = period.get(name)
        materials = {}
        total = 0.0
        for col, label in TRIP_COLUMNS:
            v = _f(p[f"c_{col}"]) if p else 0.0
            materials[col] = round(v, 2)
            total += v
        rows.append({
            "dumper_name": name,
            "materials":   materials,
            "total_trips": round(total, 2),
            "active_days": int(p["active_days"]) if p else 0,
            "shift_rows":  int(p["shift_rows"]) if p else 0,
        })

    # Trip count descending; name as the tie-break so the order is stable
    # between requests rather than depending on however MySQL returned it.
    rows.sort(key=lambda r: (-r["total_trips"], r["dumper_name"]))

    # Trips on pre-July CSV rows, which name several machines at once. Surfaced
    # so a period covering May or June shows the shortfall rather than quietly
    # reporting a total that is missing thousands of trips.
    total_expr_csv = " + ".join(
        f"COALESCE(CAST(NULLIF(TRIM(`{col}`),'') AS DECIMAL(14,2)), 0)" for col, _ in TRIP_COLUMNS
    )
    # The Daily Shift Report has one unit per row and so no CSV rows at all:
    # only the old table's part of the window can hold any.
    csv_sql = text(f"""
        SELECT COUNT(*) AS n, COALESCE(SUM({total_expr_csv}), 0) AS trips
        FROM   mines_tipper_details
        WHERE  equipment_name LIKE '%,%'
          AND  (UPPER(TRIM(equipment_name)) LIKE 'MAN-%'
                OR UPPER(TRIM(equipment_name)) LIKE 'PRIMA-%')
          AND  Prod_date BETWEEN :fd AND :td
    """)
    un = shift_log.answer(
        from_date, to_date,
        old=lambda a, b: db.execute(csv_sql, {"fd": a, "td": b}).fetchone(),
        new=lambda pg, a, b: None,
        merge=lambda x, y: x)

    totals = {col: round(sum(r["materials"][col] for r in rows), 2) for col, _ in TRIP_COLUMNS}
    return {
        "unattributed_rows":  int(un.n or 0) if un else 0,
        "unattributed_trips": round(_f(un.trips), 2) if un else 0.0,
        "from_date": from_date.isoformat(),
        "to_date":   to_date.isoformat(),
        "columns":   [{"key": col, "label": label} for col, label in TRIP_COLUMNS],
        "rows":      rows,
        "totals":    totals,
        "total_trips":     round(sum(r["total_trips"] for r in rows), 2),
        "dumpers_total":   len(rows),
        "dumpers_active":  sum(1 for r in rows if r["total_trips"] > 0),
    }
