"""The mine's shift log, read from the Daily Shift Report.

WHY THIS EXISTS. OEE, the LCM and the tipper OEE were written against the old
IMOS shift-log form, MySQL balcorpdb.mines_tipper_details: one varchar row per
machine per shift. From 10 December 2026 the mine enters the Daily Shift
Report (minehub.dsr_*) instead, and the old form's history from 1 July 2026
was copied into it (minehub/backfill_dsr_from_tipper_details.py, migration
196). This module answers the questions those three screens asked of the old
table — the same figures, in the same shape — from the dsr tables.

THE CUTOVER IS READ, NOT TYPED. The first day the Daily Shift Report holds
is where it takes over; anything before that is still answered by the old
table, because before July the old form wrote several machines into one row
("470-7,MAN-67,80,...") and those rows could not be copied unit by unit. So a
window that starts in June is answered by both, each for its own days, and
added. The two never overlap: a day is in one or the other.

HOW A ROW FINDS ITS MACHINE. Through the unit's link to the OEE fleet master
(dsr_unit.oee_equip_id -> oee_equip_master), so the match is by id and not by
spelling. A unit with no link falls back to its shift-log name, matched the
way the old table's collation matched — case and outer spaces ignored.

WHAT EACH OLD COLUMN BECOMES.
    trip columns      dsr_material, through dsr_material_column.shift_log_column
                      (REHANDLING columns have none: the old form had no such
                      column, so they are not part of these sums)
    loss columns      dsr_loss, by column_code (the codes ARE the old names)
    running_hours     the hours as the old form entered them for copied rows,
                      else CMR - OMR
    deviation_hours   likewise as entered, else shift hours - run hours
    planned columns   sunday_holiday_weekly_off / no_excavation_plan /
                      planned_shut_down_hr have no column in the Daily Shift
                      Report; they were 0 on every old row, and read as 0.

WHO READS IT. Every reader of the old table goes through answer() below:
oee (shift sums, first-seen days), lcm (_shift_hours, which also feeds
_downtime and _per_machine_hours, and the loss-head list), tipper_oee (trips
per truck), equipment (the MAN / PRIMA dumper trip table). data_health probes
dsr_unit_shift instead of the old table.

IF MINEHUB CANNOT BE REACHED the whole window is answered by the old table, as
it was before the switch, and a warning is logged. A screen must not go blank
because one database is down -- the same rule sap_source applies to the SAP
feed. The old table then holds only what the old form wrote (and the 10-12
December 2026 days copied into it by minehub/copy_dsr_to_tipper_details.py).
"""
from __future__ import annotations

import contextlib
import logging
import time
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable, Iterator

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# The old table's trip columns, in its own names. OEE weights them.
TRIP_COLUMNS = ("ore_quantity", "lg_quantity", "ob_quantity", "silt_quantity",
                "boulder", "tailing", "feed_to_cobp")

_CUT: dict = {"at": 0.0, "v": None}
D0 = Decimal(0)   # sums kept exact, as the old SQL's DECIMAL sums were


def cutover(pg: Session) -> date | None:
    """The first day the Daily Shift Report holds — from it on, it answers."""
    now = time.monotonic()
    if now - _CUT["at"] > 300:
        _CUT["v"] = pg.execute(text("SELECT min(report_date) FROM minehub.dsr_report")).scalar()
        _CUT["at"] = now
    return _CUT["v"]


def split(fd: date, td: date, cut: date | None) -> tuple[tuple | None, tuple | None]:
    """The window as (old-table part, Daily Shift Report part); either may be None."""
    if cut is None:
        return (fd, td), None
    old = (fd, min(td, cut - timedelta(days=1))) if fd < cut else None
    new = (max(fd, cut), td) if td >= cut else None
    return old, new


@contextlib.contextmanager
def session() -> Iterator[Session | None]:
    """A minehub session for one read, or None if minehub is not configured."""
    from app.minehub_db import SessionLocal
    if SessionLocal is None:
        yield None
        return
    pg = SessionLocal()
    try:
        yield pg
    finally:
        pg.rollback()
        pg.close()


def answer(fd: date, td: date,
           old: Callable[[date, date], object],
           new: Callable[[Session, date, date], object],
           merge: Callable[[object, object], object]):
    """One reader's answer for a window: the old table for the days before the
    cutover, the Daily Shift Report from it on, merged when both hold a part.

    A window wholly before the cutover is the old reader's own answer,
    untouched. The Daily Shift Report part is read FIRST, so that if minehub
    fails nothing has been read twice: the whole window then goes to the old
    reader, exactly as before the switch.
    """
    try:
        with session() as pg:
            if pg is None:
                raise RuntimeError("minehub is not configured")
            old_part, new_part = split(fd, td, cutover(pg))
            got_new = new(pg, *new_part) if new_part else None
    except Exception:                                    # noqa: BLE001 -- see docstring
        logger.warning("shift log: Daily Shift Report unreadable, answering %s..%s "
                       "from mines_tipper_details", fd, td, exc_info=True)
        return old(fd, td)
    if old_part is None:
        return got_new
    got_old = old(*old_part)
    return got_old if new_part is None else merge(got_old, got_new)


def loss_columns(pg: Session) -> list[str]:
    """Every loss head the Daily Shift Report carries, in the sheet's order."""
    return [r[0] for r in pg.execute(text(
        "SELECT column_code FROM minehub.dsr_loss_column ORDER BY sort_order, column_code"))]


# One row per unit per shift, with the names it can be matched by.
_ROWS = """
    SELECT s.report_date, s.shift_code, s.unit_id,
           m.equipment_name                                              AS oee_name,
           upper(btrim(coalesce(m.name_shift_log, u.name_shift_log, u.name))) AS log_key,
           btrim(coalesce(m.name_shift_log, u.name_shift_log, u.name))   AS log_name,
           coalesce(s.entered_run_hours, s.run_hours)                    AS run,
           coalesce(s.entered_deviation_hours, r.shift_hours - s.run_hours) AS dev
      FROM minehub.dsr_unit_shift s
      JOIN minehub.dsr_report r USING (report_date, shift_code)
      JOIN minehub.dsr_unit u   USING (unit_id)
      LEFT JOIN minehub.oee_equip_master m ON m.id = u.oee_equip_id
     WHERE s.report_date BETWEEN :fd AND :td
"""
_TRIPS = """
    SELECT x.report_date, x.shift_code, x.unit_id, lower(c.shift_log_column) AS col, sum(x.qty) AS v
      FROM minehub.dsr_material x JOIN minehub.dsr_material_column c USING (column_code)
     WHERE c.shift_log_column IS NOT NULL AND x.report_date BETWEEN :fd AND :td
     GROUP BY 1, 2, 3, 4
"""
_LOSS = """
    SELECT report_date, shift_code, unit_id, column_code AS col, sum(hours) AS v
      FROM minehub.dsr_loss WHERE report_date BETWEEN :fd AND :td GROUP BY 1, 2, 3, 4
"""


def _matcher(names: list[str]):
    """name -> machine, the way the old equality matched: the fleet link
    first, then the shift-log name with case and outer spaces ignored."""
    exact = set(names)
    by_key = {n.strip().upper(): n for n in names}

    def match(row) -> str | None:
        if row.oee_name in exact:
            return row.oee_name
        return by_key.get(row.log_key)
    return match


_MEMO: dict = {}
_MEMO_TTL = 20.0      # seconds; one page load, not a cache anyone waits on


def _read(pg: Session, fd: date, td: date):
    """Every unit-shift in the window with its trips and losses.

    Remembered for a few seconds, because the LCM by Equipment asks for the
    same window once per machine (_per_machine_hours) -- twenty reads of one
    answer otherwise. Short enough that a shift saved a moment ago shows on
    the next refresh."""
    now = time.monotonic()
    hit = _MEMO.get((fd, td))
    if hit and now - hit[0] < _MEMO_TTL:
        return hit[1]
    got = _read_now(pg, fd, td)
    if len(_MEMO) > 32:
        _MEMO.clear()
    _MEMO[(fd, td)] = (now, got)
    return got


def _read_now(pg: Session, fd: date, td: date):
    p = {"fd": fd, "td": td}
    rows = pg.execute(text(_ROWS), p).fetchall()
    trips: dict = defaultdict(dict)
    for r in pg.execute(text(_TRIPS), p):
        trips[(r.report_date, r.shift_code, r.unit_id)][r.col] = r.v
    loss: dict = defaultdict(dict)
    for r in pg.execute(text(_LOSS), p):
        loss[(r.report_date, r.shift_code, r.unit_id)][r.col] = r.v
    return rows, trips, loss


def machine_sums(pg: Session, fd: date, td: date, names: list[str]) -> dict[str, dict]:
    """oee._shift_all_sql's answer, per machine: the same keys, the same sums."""
    rows, trips, loss = _read(pg, fd, td)
    match = _matcher(names)
    out: dict[str, dict] = {}
    for r in rows:
        mach = match(r)
        if mach is None:
            continue
        k = (r.report_date, r.shift_code, r.unit_id)
        t, l = trips.get(k, {}), loss.get(k, {})
        o = out.setdefault(mach, {"machine": mach, "holiday_hrs": D0, "no_plan_hrs": D0,
                                  "planned_sd_hrs": D0, "deviation_hrs": D0, "running_hrs": D0,
                                  "log_bd_hrs": D0, "log_pm_hrs": D0, "shift_rows": 0,
                                  "actual_cum": D0, "ore_cum": D0, "ob_cum": D0, "other_cum": D0})
        g = lambda c: t.get(c, D0)
        o["deviation_hrs"] += r.dev or D0
        o["running_hrs"] += r.run or D0
        o["log_bd_hrs"] += l.get("breakdown", D0)
        o["log_pm_hrs"] += l.get("maintenance", D0)
        o["shift_rows"] += 1
        o["actual_cum"] += (g("ore_quantity") + g("lg_quantity") + g("ob_quantity") + g("boulder")
                            + g("tailing") + g("feed_to_cobp")) * 6 + g("silt_quantity") * 4
        o["ore_cum"] += (g("ore_quantity") + g("lg_quantity")) * 6
        o["ob_cum"] += (g("ob_quantity") + g("boulder")) * 6
        o["other_cum"] += (g("tailing") + g("feed_to_cobp")) * 6 + g("silt_quantity") * 4
    return out


def seen_days(pg: Session, names: list[str], before: date | None = None) -> list[tuple[str, date]]:
    """(machine, day) for every day each machine was logged — oee._seen_days_sql."""
    p = {"td": before or date(9999, 12, 31)}
    rows = pg.execute(text("""
        SELECT DISTINCT s.report_date, m.equipment_name AS oee_name,
               upper(btrim(coalesce(m.name_shift_log, u.name_shift_log, u.name))) AS log_key
          FROM minehub.dsr_unit_shift s
          JOIN minehub.dsr_unit u USING (unit_id)
          LEFT JOIN minehub.oee_equip_master m ON m.id = u.oee_equip_id
         WHERE s.report_date <= :td"""), p).fetchall()
    match = _matcher(names)
    return sorted({(m, r.report_date) for r in rows if (m := match(r))})


def head_sums(pg: Session, names: list[str], fd: date, td: date, columns: list[str]) -> dict:
    """lcm._shift_hours' answer for one machine group: per-head hours, rows, days."""
    rows, trips, loss = _read(pg, fd, td)
    match = _matcher(names)
    out = {c: D0 for c in columns}
    n_rows, days = 0, set()
    for r in rows:
        if match(r) is None:
            continue
        n_rows += 1
        days.add(r.report_date)
        l = loss.get((r.report_date, r.shift_code, r.unit_id), {})
        for c in columns:
            out[c] += l.get(c, D0)
    out["_rows"] = n_rows
    out["_days"] = len(days)
    return out


def vehicle_sums(pg: Session, fd: date, td: date) -> dict[str, dict]:
    """tipper_oee._SHIFT_SQL's answer, keyed by shift-log name: trips (the old
    `total`, the sum of the seven trip columns), run hours, breakdown, days."""
    rows, trips, loss = _read(pg, fd, td)
    out: dict[str, dict] = {}
    days: dict[str, set] = defaultdict(set)
    for r in rows:
        k = (r.report_date, r.shift_code, r.unit_id)
        o = out.setdefault(r.log_name, {"trips": D0, "run": D0, "bd": D0, "days": 0})
        o["trips"] += sum((trips.get(k, {}).get(c, D0) for c in TRIP_COLUMNS), D0)
        o["run"] += r.run or D0
        o["bd"] += loss.get(k, {}).get("breakdown", D0)
        days[r.log_name].add(r.report_date)
    for n, o in out.items():
        o["days"] = len(days[n])
    return out


def unit_trip_sums(pg: Session, fd: date, td: date) -> dict[str, dict]:
    """equipment.get_dumper_trips' period read, keyed the way it keys: the
    shift-log name trimmed and upper-cased. Per name: each trip column's sum,
    the unit-shifts, and the days logged."""
    rows, trips, _ = _read(pg, fd, td)
    out: dict[str, dict] = {}
    for r in rows:
        k = (r.report_date, r.shift_code, r.unit_id)
        o = out.setdefault(r.log_key, {"cols": {c: D0 for c in TRIP_COLUMNS},
                                       "shift_rows": 0, "days": set()})
        for c in TRIP_COLUMNS:
            o["cols"][c] += trips.get(k, {}).get(c, D0)
        o["shift_rows"] += 1
        o["days"].add(r.report_date)
    return out


def logged_keys(pg: Session) -> list[str]:
    """Every shift-log name (trimmed, upper-cased) with at least one shift in
    the Daily Shift Report, ever -- the dumper table's full roster."""
    return [r[0] for r in pg.execute(text("""
        SELECT DISTINCT upper(btrim(coalesce(m.name_shift_log, u.name_shift_log, u.name)))
          FROM minehub.dsr_unit u
          LEFT JOIN minehub.oee_equip_master m ON m.id = u.oee_equip_id
         WHERE EXISTS (SELECT 1 FROM minehub.dsr_unit_shift s WHERE s.unit_id = u.unit_id)"""))]
