"""OEE for the tipper fleet — old (MAN) and new (PRIMA), as two tables.

Asked for by the mine on 26 October 2026, to sit below the excavator tables and
reproduce the workbook they keep by hand.

── THE FORMULAE, AS THE MINE STATED THEM ────────────────────────────────────
    Availability = (God Hrs − BD Hrs) ÷ God Hrs
    Utilisation  = Engine Hrs ÷ (God Hrs − BD Hrs)
    Yield        = Actual Trip ÷ Ideal Trip
    OEE          = Availability × Utilisation × Yield

Availability and Utilisation are the SAME definitions the MIS Equipment screen
and the excavator table already use, so a reader comparing screens sees one
meaning per word. Yield is new here: the excavator table calls its third factor
Performance and measures volume against capacity, while a tipper is measured in
trips against the trips it should have turned.

NOTHING IS CAPPED. The excavator table caps Utilisation at 100 because an
unclosed breakdown notification shrinks its denominator while the machine keeps
working. Here the mine asked for the arithmetic as written, so a figure over
100% is printed as it falls out — it is a visible signal that the breakdown
hours behind it are wrong, which a cap would hide. See the 26 October finding
on unclosed notifications.

── WHERE EACH NUMBER COMES FROM, AND WHY IT DIFFERS BETWEEN THE TWO TABLES ──
                    OLD (MAN)                      NEW (PRIMA)
  God Hrs           days × 24                      days × 24
  Engine Hrs        Technoton telematics           shift log running_hours
  BD Hrs            SAP M2 notifications           shift log breakdown
  Ideal Trip        Engine Hrs × 1.5               Engine Hrs × 1.5
  Actual Trip       shift log, all trip classes    shift log, all trip classes

THE SPLIT IS NOT A PREFERENCE, IT IS WHAT EXISTS. The ten PRIMA tippers have no
Technoton unit (0 rows) and no SAP equipment record (0 notifications), so
neither telematics nor SAP can say anything about them at all. The shift log is
the only place they appear. Confirmed with the mine before building this.

Each row therefore carries `engine_source` and `bd_source` so the table can say
which, rather than one footnote claiming telematics for thirty-seven machines.

── IDEAL TRIP ───────────────────────────────────────────────────────────────
The mine supplied a fixed Ideal Trip per machine. For the MAN fleet every one
of those eighteen figures is EXACTLY its engine hours × 1.5 over 1-21 October —
not approximately, exactly, on all eighteen. They are therefore a rate, not a
constant, and hardcoding them would silently break Yield on every other date
range: a ten-day window would read about half its true yield. So MAN ideal trips
are computed at 1.5 trips per engine-hour and reproduce the mine's own numbers.

PRIMA KEPT THOSE SUPPLIED CONSTANTS UNTIL 7 NOVEMBER 2026, and it was wrong.
A constant does not scale with the window, so the same truck was asked for 323
trips over two days, five days and thirty-one. PRIMA Yield therefore meant
something only over the one period the constants were set for: 15.12% over
1-5 November against the MAN fleet's 90.08%, which reads as a collapsed fleet
rather than as a mis-stated denominator.

It was kept because the supplied constants, divided by their own engine hours,
scatter with no rate behind them. But the TRUCKS have one: over 1-5 November
the ten turned between 1.02 and 1.32 trips per engine-hour, against the MAN
fleet's 1.35. So both fleets now use the same formula and the same 1.50, which
is the mine's own figure, per machine and editable on the Equipment Status
Selector.

A FIXED FIGURE IS STILL STORABLE, for a truck the mine genuinely measures that
way -- `ideal_trip_fixed` on the settings row, used when no rate is set. The
table constraint allows one or the other and never both, so no row can leave a
reader guessing which applied.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import breakdown as bd
from app.services import equipment_settings as eqs
from app.services import shift_log

OLD, NEW = "old", "new"

TELEMATICS, SHIFT_LOG, SAP = "telematics", "shift_log", "sap"

#: Trips a tipper should turn per engine-hour. The mine's own Ideal Trip column
#: divided by its own Engine Hrs gives exactly this on all 18 working MAN
#: tippers, so it is their figure, not an assumption of ours.
TRIPS_PER_ENGINE_HOUR = 1.5

#: The old fleet, in the mine's order. Listed rather than discovered so a truck
#: that did not work still appears as a row of zeros, which is how the mine's
#: own sheet reads it — MAN12, MAN41, MAN50 and the rest are on the roster.
OLD_TIPPERS: tuple[str, ...] = (
    "MAN11", "MAN12", "MAN14", "MAN18", "MAN20", "MAN41", "MAN43", "MAN49",
    "MAN50", "MAN51", "MAN52", "MAN53", "MAN55", "MAN56", "MAN57", "MAN58",
    "MAN65", "MAN66", "MAN67", "MAN69", "MAN71", "MAN72", "MAN74", "MAN75",
    "MAN77", "MAN80", "MAN81",
)

#: The new fleet with its fixed Ideal Trip, as supplied by the mine.
NEW_TIPPER_IDEAL: dict[str, int] = {
    "PRIMA - 5135": 323, "PRIMA - 5235": 317, "PRIMA - 5335": 342,
    "PRIMA - 5435": 328, "PRIMA - 5535": 338, "PRIMA - 5635": 304,
    "PRIMA - 5735": 246, "PRIMA - 5835": 332, "PRIMA - 5935": 352,
    "PRIMA - 6035": 325,
}

# ── THREE SYSTEMS, THREE SPELLINGS OF THE SAME TRUCK ─────────────────────────
# Telematics says MAN11, the shift log says MAN-11, SAP says
# "MAN-11 (TIPPER)", and the mine's sheet says MAN11. Every join here goes
# through these two functions so the mapping lives in one place; a truck lost to
# a hyphen reads as a truck that did no work, which is indistinguishable from
# the real thing.
def _log_name(display: str) -> str:
    """Display name -> equipment_name in mines_tipper_details."""
    if display.startswith("MAN"):
        return f"MAN-{display[3:]}"
    return display.replace(" - ", "-")          # 'PRIMA - 5135' -> 'PRIMA-5135'


def _sap_name(display: str) -> str:
    """Display name -> DESC_TECH_OBJECT in zpm_iw29_notifications."""
    return f"MAN-{display[3:]} (TIPPER)"


# Engine hours, one settled row per vehicle per day, from minehub.
#
# The Technoton minute feed is cumulative within a day, so summing its rows
# would count the same hours 1440 times over. Against MySQL that was guarded by
# joining back on MAX(tripDate) to keep one row per machine-day. The _daily
# table IS one row per machine-day — its primary key is (report_date,
# vehicle_desc) — so the guard is the table now, and the join is gone.
#
# This is the same source and the same shape _last_snap_tipper uses in
# services/equipment.py, which is why the two screens agree on a machine's
# hours. They have to be ported together or they stop agreeing.
_ENGINE_SQL = text("""
    SELECT t.vehicle_desc AS veh,
           ROUND(SUM(EXTRACT(EPOCH FROM
                NULLIF(t.engine_hours, '')::interval) / 3600.0)::numeric, 2) AS eng
    FROM   minehub.technoton_man_utilization_daily t
    WHERE  t.report_date >= :f AND t.report_date < :t_next
      AND  t.vehicle_desc LIKE 'MAN%'
    GROUP BY t.vehicle_desc
""")

# Trips, running hours and breakdown from the mine's own shift log.
#
# ACTUAL TRIP IS EVERY CLASS THE TRUCK CARRIED, not ore alone: ore, LG, OB,
# silt, boulder, tailing and COB feed. A tipper on overburden all month has
# still turned its trips, and counting only ore would print it as idle. The
# `total` column already holds exactly that sum, and is used rather than
# re-adding the seven parts so this agrees with whatever the mine sees on its
# own entry screen.
#
# Stored as VARCHAR, every one of them, so each needs NULLIF(TRIM(...)) before
# CAST or a blank cell raises instead of counting as nothing.
_SHIFT_SQL = text("""
    SELECT equipment_name AS veh,
           ROUND(SUM(CAST(NULLIF(TRIM(total),         '') AS DECIMAL(12,2))), 2) AS trips,
           ROUND(SUM(CAST(NULLIF(TRIM(running_hours), '') AS DECIMAL(12,2))), 2) AS run_hrs,
           ROUND(SUM(CAST(NULLIF(TRIM(breakdown),     '') AS DECIMAL(12,2))), 2) AS bd_hrs,
           COUNT(DISTINCT Prod_date) AS days_logged
    FROM   mines_tipper_details
    WHERE  Prod_date BETWEEN :f AND :t
    GROUP BY equipment_name
""")


def _shift_by_vehicle_old(db: Session, fd: date, td: date) -> dict[str, dict]:
    """Trips, run hours, breakdown and days per truck, from the OLD table."""
    shift: dict[str, dict] = {}
    for r in db.execute(_SHIFT_SQL, {"f": fd, "t": td}):
        shift[str(r.veh).strip()] = {
            "trips": _f(r.trips), "run": _f(r.run_hrs),
            "bd": _f(r.bd_hrs), "days": int(r.days_logged or 0),
        }
    return shift


def _shift_by_vehicle(db: Session, fd: date, td: date) -> dict[str, dict]:
    """The same, keyed by shift-log name: the Daily Shift Report, and the old
    table only for days before it (services/shift_log.py). The two parts never
    share a day, so every figure, days included, adds."""
    def new(pg, a, b):
        return {n: {"trips": _f(v["trips"]), "run": _f(v["run"]),
                    "bd": _f(v["bd"]), "days": v["days"]}
                for n, v in shift_log.vehicle_sums(pg, a, b).items()}

    def merge(x, y):
        out = {k: dict(v) for k, v in x.items()}
        for k, v in y.items():
            o = out.setdefault(k, {"trips": 0.0, "run": 0.0, "bd": 0.0, "days": 0})
            for f in o:
                o[f] += v[f]
        return out

    return shift_log.answer(fd, td, old=lambda a, b: _shift_by_vehicle_old(db, a, b),
                            new=new, merge=merge)


def _f(v: Any) -> float:
    return float(v or 0)


def _pct(num: float, den: float) -> float | None:
    """A percentage, or None when the denominator says the question is empty.

    None, never nought. Zero reads as "it was available and did not run", and
    for a machine whose whole period was breakdown — or whose Ideal Trip is
    zero because it recorded no engine hours — that is the opposite of true.
    """
    return round(num / den * 100.0, 2) if den > 0 else None


def _row(display: str, generation: str, god: float, eng: float, bd_hrs: float,
         ideal: float, actual: float, engine_source: str, bd_source: str,
         days_logged: int) -> dict:
    available = round(god, 2) - round(bd_hrs, 2)

    # ROUNDED BEFORE THE RATIO, NOT AFTER. Engine Hrs x 1.5 gives 311.175 trips,
    # and a truck cannot turn a fifth of a trip. Computing Yield from the
    # unrounded figure while printing the rounded one leaves the row failing its
    # own arithmetic: a reader dividing the two columns on screen would get a
    # different answer from the column beside them, which is exactly the kind of
    # discrepancy that costs a dashboard its credibility.
    ideal  = float(round(ideal))
    actual = float(round(actual))

    availability = _pct(available, god)
    utilisation  = _pct(eng, available)
    yield_pct    = _pct(actual, ideal)

    # OEE only exists where all three factors do. Treating a missing factor as
    # 1.0 would quietly promote a machine with no Ideal Trip above one that
    # worked and fell short.
    oee = (round(availability * utilisation * yield_pct / 10000.0, 2)
           if None not in (availability, utilisation, yield_pct) else None)

    return {
        "machine":        display,
        "generation":     generation,
        "god_hours":      round(god, 2),
        "engine_hrs":     round(eng, 2),
        "bd_hours":       round(bd_hrs, 2),
        "available_hrs":  round(max(available, 0.0), 2),
        "ideal_trip":     round(ideal, 0),
        "actual_trip":    round(actual, 0),
        "availability":   availability,
        "utilisation":    utilisation,
        "yield_pct":      yield_pct,
        "oee":            oee,
        "engine_source":  engine_source,
        "bd_source":      bd_source,
        # How many days of the window this truck appears in the shift log at
        # all. A truck logged on 12 of 21 days has not necessarily been idle for
        # nine — it may simply not have been written down, and Actual Trip
        # cannot tell the two apart.
        "days_logged":    days_logged,
    }


def _roll_up(rows: list[dict], generation: str) -> dict:
    """Weighted roll-up: sum the hours and trips, then apply the formulae once.

    Never an average of the machine percentages — a truck that worked two days
    would count as much as one that worked the month.
    """
    god    = sum(r["god_hours"]   for r in rows)
    eng    = sum(r["engine_hrs"]  for r in rows)
    bd_hrs = sum(r["bd_hours"]    for r in rows)
    ideal  = sum(r["ideal_trip"]  for r in rows)
    actual = sum(r["actual_trip"] for r in rows)
    available = round(god, 2) - round(bd_hrs, 2)

    availability = _pct(available, god)
    utilisation  = _pct(eng, available)
    yield_pct    = _pct(actual, ideal)
    oee = (round(availability * utilisation * yield_pct / 10000.0, 2)
           if None not in (availability, utilisation, yield_pct) else None)

    return {
        "generation":    generation,
        "god_hours":     round(god, 2),
        "engine_hrs":    round(eng, 2),
        "bd_hours":      round(bd_hrs, 2),
        "available_hrs": round(max(available, 0.0), 2),
        "ideal_trip":    round(ideal, 0),
        "actual_trip":   round(actual, 0),
        "availability":  availability,
        "utilisation":   utilisation,
        "yield_pct":     yield_pct,
        "oee":           oee,
        "machine_count": len(rows),
        # Trucks on the roster that the shift log never mentions in this window.
        "unlogged":      [r["machine"] for r in rows if r["days_logged"] == 0],
    }


def get_tipper_oee(db: Session, mh: Session,
                   from_date: date, to_date: date) -> dict:
    """Both tipper tables and their roll-ups, for the selected range.

    Two sessions: `db` is the shared MySQL, which still holds the mine's
    own shift log and the SAP breakdown notifications; `mh` is minehub,
    where the Technoton engine hours moved on 17 November 2026.
    """
    days = (to_date - from_date).days + 1
    god  = max(days, 0) * 24.0

    # THE ROSTER, AS THE MINE SET IT FOR THE DAY THE WINDOW OPENS. Resolved on
    # from_date, matching the excavator table and the excavation plan: the
    # settings change on a date, so a range crossing one is answered by the
    # version in force when it opened rather than by a blend of two.
    #
    # The module constants are the fallback and nothing more — if minehub is
    # unreachable these two tables still render what they rendered before the
    # selector existed, and the response says which source answered.
    fleet = eqs.tippers(from_date)
    from_table = fleet is not None
    if from_table:
        old_names = fleet["old"]
        new_names = fleet["new"]
        rate_by   = fleet["rate"]
        fixed_by  = fleet["fixed"]
        log_of    = lambda n: fleet["log_name"].get(n) or _log_name(n)
        sap_of    = lambda n: fleet["sap_name"].get(n) or _sap_name(n)
    else:
        old_names = OLD_TIPPERS
        new_names = tuple(NEW_TIPPER_IDEAL)
        rate_by   = {}
        fixed_by  = dict(NEW_TIPPER_IDEAL)
        log_of    = _log_name
        sap_of    = _sap_name

    def ideal_trips(name: str, eng: float) -> float:
        """What this truck should have turned in the hours it ran.

        ONE FORMULA FOR BOTH FLEETS since 7 November 2026: engine hours times
        the trips-per-hour the mine sets for that machine. A rate scales with
        the window, which a Yield read over an arbitrary date range has to.

        `ideal_trip_fixed` is honoured where a rate is absent, for a truck the
        mine genuinely measures against a flat target -- and it is also what
        the FALLBACK uses, so an unreachable minehub still reproduces exactly
        what this table showed before the settings moved into it.
        """
        rate = rate_by.get(name)
        if rate:
            return eng * float(rate)
        fixed = fixed_by.get(name)
        if fixed is not None:
            return float(fixed)
        return eng * TRIPS_PER_ENGINE_HOUR

    engine = {r.veh: _f(r.eng)
              for r in mh.execute(_ENGINE_SQL,
                                  {"f": from_date,
                                   "t_next": date.fromordinal(to_date.toordinal() + 1)})}

    shift = _shift_by_vehicle(db, from_date, to_date)

    # SAP breakdown for the MAN fleet, on the same definition every other screen
    # uses — merged per machine, selected by the range it was raised in.
    sap_bd = bd.hours_by(
        db, key="DESC_TECH_OBJECT", from_date=from_date, to_date=to_date,
        where=("MAINTENANCE_PLANT = :plant AND MAIN_WORK_CENTER = :wc"
               " AND NOTIFICATION_TYPE = :ntype"
               " AND DESC_TECH_OBJECT LIKE 'MAN-%'"),
        bind={"plant": "1200", "wc": "MINEAUTO", "ntype": "M2"})

    old_rows = []
    for name in old_names:
        log = shift.get(log_of(name), {})
        eng = engine.get(name, 0.0)
        old_rows.append(_row(
            display=name, generation=OLD, god=god, eng=eng,
            bd_hrs=sap_bd.get(sap_of(name), 0.0),
            # The mine's own rate, so the figures reproduce their sheet and
            # still move when the date range does.
            ideal=ideal_trips(name, eng),
            actual=log.get("trips", 0.0),
            engine_source=TELEMATICS, bd_source=SAP,
            days_logged=log.get("days", 0)))

    new_rows = []
    for name in new_names:
        log = shift.get(log_of(name), {})
        # No Technoton unit on these ten, so the shift log is the only record
        # of hours that exists for them -- and it is therefore also what the
        # rate is applied to.
        eng = log.get("run", 0.0)
        new_rows.append(_row(
            display=name, generation=NEW, god=god,
            eng=eng,
            # Read from the shift log's own breakdown column at the mine's
            # instruction. It is zero today for every tipper; this reports
            # whatever is entered, so the column fills itself once they start.
            bd_hrs=log.get("bd", 0.0),
            ideal=ideal_trips(name, eng),
            actual=log.get("trips", 0.0),
            engine_source=SHIFT_LOG, bd_source=SHIFT_LOG,
            days_logged=log.get("days", 0)))

    return {
        "old_machines": old_rows,
        "new_machines": new_rows,
        "roster_source": "table" if from_table else "fallback",
        "roster_as_on": from_date.isoformat(),
        "old_fleet":    _roll_up(old_rows, OLD),
        "new_fleet":    _roll_up(new_rows, NEW),
    }
