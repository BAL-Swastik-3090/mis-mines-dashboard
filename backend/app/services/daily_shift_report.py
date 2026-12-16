"""The Daily Shift Report: one shift's equipment hours, material and loss hours.

The mine kept this as a workbook, one sheet per shift ("Daily Shift Report
Format.xlsx"): a block of machines (party, opening / closing hour meter,
location, type of work, material handled, and the hours it did not run split
over the loss heads), a block of dumpers (meter and trips by material), and
the shift's remark under the shift incharge's name. Migration 152 holds it.

── WHAT IS DATA, NOT CODE ──────────────────────────────────────────────────
The machines and dumpers are dsr_unit, the material columns
dsr_material_column, the loss heads dsr_loss_column (keyed by the LCM's own
column names, so controllability comes from lcm_loss_head_setting as dated).
The shifts and their length are the shift calendar's. Nothing in this file
lists any of them.

── WHAT THE SHEET CALCULATED, THE SERVER CHECKS ────────────────────────────
    R/H (run hours)  = CMR - OMR                (a generated column)
    Deviation hours  = shift hours - R/H
    Loss hours       = the sum of the loss heads; should equal the deviation
The workbook computed these but checked nothing. Here CMR below OMR, a run
longer than the shift and loss hours longer than the shift are refused; loss
hours that do not add up to the deviation are saved with a warning, since the
supervisor may be filling the shift in more than one sitting.

── A BLANK CELL IS NOT A ZERO; ONLY WHAT CHANGED IS SENT ───────────────────
As the hourly report: a cell never typed has no row, a typed 0 is a row, a
cell sent as null is cleared, and every change is logged before and after.
"""
from __future__ import annotations

from datetime import date, datetime, time as dt_time, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from . import stages

IST = timezone(timedelta(hours=5, minutes=30))
LOOKBACK_DAYS = 120        # how far back suggestions (incharge, location, work) look
PREV_LOOKBACK_DAYS = 31    # how far back the previous shift's CMR is looked for
MAX_QTY = 9999             # dsr_material CHECK
MAX_METER = 99_999_999     # numeric(12,1)
TOLERANCE = 0.05           # hours: loss total vs deviation, run vs shift
METER_JUMP_WARN = 2.0      # an OMR this many hours off the previous CMR is flagged
UNIT_FIELDS = ("party", "omr", "cmr", "location", "work_type", "remark")
TEXT_LIMITS = {"party": 60, "location": 120, "work_type": 200, "remark": 2000}


class DsrError(Exception):
    """Every problem with a save, not the first."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _rows(pg: Session, sql: str, params: dict | None = None) -> list[dict]:
    return [dict(r._mapping) for r in pg.execute(text(sql), params or {})]


def _today() -> date:
    return datetime.now(IST).date()


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


def ready(pg: Session) -> bool:
    """Migration 152 is in. Until it is, every endpoint says so plainly."""
    return pg.execute(text("SELECT to_regclass('minehub.dsr_report') IS NOT NULL")).scalar_one()


def _require_ready(pg: Session) -> None:
    if not ready(pg):
        raise DsrError(["The Daily Shift Report is not set up yet (migration 152 has not been applied)."])


# ── shifts, from the shift calendar ─────────────────────────────────────────
def _covers(s: dict, tm: dt_time) -> bool:
    a, b = s["start_time"], s["end_time"]
    return (a <= tm < b) if not s["crosses_midnight"] else (tm >= a or tm < b)


def shifts(pg: Session, d: date) -> list[dict]:
    """The rotating shifts in force on `d`, in the order the day runs them. An
    overlay shift (the office General shift: every quarter-hour of it also
    covered by another) is not a shift the sheet is filed for."""
    cal = _rows(pg, """SELECT code, name, start_time, end_time, crosses_midnight, planned_hours, valid_from
                         FROM minehub.shift_calendar
                        WHERE (valid_from IS NULL OR valid_from <= :d) AND (valid_to IS NULL OR valid_to >= :d)""",
                {"d": d})
    if not cal:   # before the calendar's first version: the earliest one
        cal = _rows(pg, """SELECT code, name, start_time, end_time, crosses_midnight, planned_hours, valid_from
                             FROM minehub.shift_calendar
                            WHERE valid_from = (SELECT min(valid_from) FROM minehub.shift_calendar)""")
    grid = [dt_time(h, m) for h in range(24) for m in (0, 15, 30, 45)]
    keep = [s for s in cal if any(_covers(s, g) and not any(_covers(o, g) for o in cal if o is not s) for g in grid)]
    keep = keep or cal
    keep.sort(key=lambda s: s["start_time"])
    return [{"code": s["code"], "name": s["name"], "start": s["start_time"].strftime("%H:%M"),
             "end": s["end_time"].strftime("%H:%M"), "hours": _f(s["planned_hours"])} for s in keep]


def _shift(pg: Session, d: date, code: str) -> dict:
    s = next((x for x in shifts(pg, d) if x["code"] == code), None)
    if not s:
        raise DsrError([f"There is no shift {code!r} on the shift calendar for {d.isoformat()}."])
    return s


# ── masters ─────────────────────────────────────────────────────────────────
def units(pg: Session, d: date | None = None, shift: str | None = None, include_inactive: bool = False) -> list[dict]:
    """The sheet's machines and dumpers in its order: the active ones, plus any
    with figures on the shift shown -- retiring a unit must not hide them.

    A row linked to the Equipment master shows the master's nickname and party,
    read live, so a change in Equipment 360 shows here at once. The stored name
    and party are only the fallback for a row not linked yet."""
    return _rows(pg, f"""
        SELECT u.unit_id, u.section,
               COALESCE(m.owner, u.party) AS party,
               COALESCE(m.label, u.name) AS name,
               u.name_shift_log, u.sort_order, u.is_active,
               u.asset_id, u.oee_equip_id, m.asset_ref, m.registration_no
          FROM minehub.dsr_unit u
          LEFT JOIN ({_ASSET_SQL}) m ON m.asset_id = u.asset_id
         WHERE {"TRUE" if include_inactive else "u.is_active"}
            OR (CAST(:d AS date) IS NOT NULL AND EXISTS (
                  SELECT 1 FROM minehub.dsr_unit_shift s
                   WHERE s.unit_id = u.unit_id AND s.report_date = :d AND s.shift_code = :s))
         ORDER BY CASE u.section WHEN 'EQUIPMENT' THEN 0 ELSE 1 END, u.sort_order, u.unit_id""",
                 {"d": d, "s": shift})


def material_columns(pg: Session) -> list[dict]:
    return _rows(pg, """SELECT column_code AS code, label, uom, for_equipment, for_dumper
                          FROM minehub.dsr_material_column WHERE is_active ORDER BY sort_order, column_code""")


def loss_columns(pg: Session, d: date) -> list[dict]:
    """The loss heads in the sheet's order, each with the LCM's controllability
    as of `d` (the settings row in force then)."""
    return _rows(pg, """
        SELECT c.column_code AS code, c.label, s.loss_type
          FROM minehub.dsr_loss_column c
          LEFT JOIN LATERAL (
                SELECT loss_type FROM minehub.lcm_loss_head_setting x
                 WHERE x.column_name = c.column_code AND x.effective_from <= :d
                 ORDER BY x.effective_from DESC LIMIT 1) s ON TRUE
         WHERE c.is_active ORDER BY c.sort_order, c.column_code""", {"d": d})


def _suggest(pg: Session, d: date) -> dict:
    since = d - timedelta(days=LOOKBACK_DAYS)
    inch = [r["v"] for r in _rows(pg, """
        SELECT shift_incharge AS v, max(report_date) AS last FROM minehub.dsr_report
         WHERE shift_incharge IS NOT NULL AND report_date >= :s GROUP BY 1 ORDER BY last DESC, 1""", {"s": since})]
    def hist(col: str) -> list[str]:
        return [r["v"] for r in _rows(pg, f"""
            SELECT {col} AS v, count(*) AS n FROM minehub.dsr_unit_shift
             WHERE {col} IS NOT NULL AND report_date >= :s GROUP BY 1 ORDER BY n DESC, 1 LIMIT 200""", {"s": since})]
    if has_locations(pg):
        # The report's own list (migration 153): the only names the column takes.
        locs = [x["name"] for x in locations(pg)]
    else:
        # Before 153: what the sheet has used, then the portal's location names.
        locs = hist("location")
        seen = {x.lower() for x in locs}
        for r in _rows(pg, """SELECT name FROM minehub.location
                               WHERE status = 'ACTIVE' AND location_type <> 'SITE' ORDER BY location_type, name"""):
            if r["name"].lower() not in seen:
                locs.append(r["name"])
                seen.add(r["name"].lower())
    parties = [r["v"] for r in _rows(pg, """SELECT DISTINCT party AS v FROM minehub.dsr_unit
                                             WHERE party IS NOT NULL ORDER BY 1""")]
    return {"incharges": inch, "locations": locs, "work_types": hist("work_type"), "parties": parties}


# ── the shift incharge, picked from the employee master ─────────────────────
# Management maps the incharge to a person: the box offers names from
# balcorpdb.v_employee_master (the view, not the SAP table under it — see
# services/people.py) and stores the pick as "NAME (EMPID)", so the sheet and
# its workbook read as before and the id travels with the name. No new column:
# dsr_report.shift_incharge is varchar(120) and takes it as it is.
EMP_TBL = "balcorpdb.v_employee_master"
_EMP_ID_TAIL = r"\(([^()]+)\)\s*$"


def employees(pg: Session, q: str, actor: str, limit: int = 20) -> list[dict]:
    """Employees whose name (every word typed) or id matches `q`.

    Ranked, from the data alone: an exact id first, then people already named
    incharge on this report, then the signed-in user's own plant, then names
    that start with what was typed. Employees marked Withdrawn are left out."""
    words = [w for w in q.strip().split() if w][:6]
    if not words:
        return []
    esc = lambda w: w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pats = [f"%{esc(w)}%" for w in words]
    whole = q.strip()
    return _rows(pg, f"""
        WITH me AS (SELECT plant_cd FROM {EMP_TBL} WHERE empid = :actor LIMIT 1),
             used AS (SELECT substring(shift_incharge from :tail) AS empid, count(*) AS n
                        FROM minehub.dsr_report WHERE shift_incharge ~ :tail GROUP BY 1)
        SELECT e.empid, e.empname AS name, e.designation, e.department, e.plant_name
          FROM {EMP_TBL} e
          LEFT JOIN used u ON u.empid = e.empid
         WHERE e.status IS DISTINCT FROM 'Withdrawn'
           AND e.empname IS NOT NULL AND btrim(e.empname) <> ''
           AND (e.empname ILIKE ALL(:pats) OR e.empid ILIKE :idpat)
         ORDER BY (e.empid = :whole) DESC,
                  coalesce(u.n, 0) DESC,
                  (e.plant_cd IS NOT DISTINCT FROM (SELECT plant_cd FROM me)) DESC,
                  (e.empname ILIKE :startpat) DESC,
                  e.empname, e.empid
         LIMIT :n""",
        {"actor": actor or "", "tail": _EMP_ID_TAIL, "pats": pats, "idpat": f"{esc(whole)}%",
         "whole": whole, "startpat": f"{esc(whole)}%", "n": max(1, min(limit, 50))})


def _prev_cmr(pg: Session, d: date, code: str, order: list[str]) -> dict[int, dict]:
    """Each unit's closing meter on the latest shift BEFORE this one: the
    next opening reading, so the supervisor types only the CMR."""
    idx = order.index(code) if code in order else len(order)
    earlier_today = order[:idx]
    rows = _rows(pg, """
        SELECT unit_id, report_date, shift_code, cmr FROM minehub.dsr_unit_shift
         WHERE cmr IS NOT NULL AND report_date >= :since
           AND (report_date < :d OR (report_date = :d AND shift_code = ANY(:earlier)))""",
                 {"since": d - timedelta(days=PREV_LOOKBACK_DAYS), "d": d, "earlier": earlier_today})
    rank = {c: i for i, c in enumerate(order)}
    out: dict[int, dict] = {}
    for r in rows:
        k = (r["report_date"], rank.get(r["shift_code"], -1))
        cur = out.get(r["unit_id"])
        if cur is None or k > cur["_k"]:
            out[r["unit_id"]] = {"_k": k, "cmr": _f(r["cmr"]), "date": r["report_date"].isoformat(), "shift": r["shift_code"]}
    for v in out.values():
        v.pop("_k")
    return out


# ── one shift ───────────────────────────────────────────────────────────────
def form(pg: Session, d: date, code: str) -> dict:
    _require_ready(pg)
    all_shifts = shifts(pg, d)
    s = _shift(pg, d, code)
    rep = _rows(pg, """SELECT shift_hours, shift_incharge, remarks FROM minehub.dsr_report
                        WHERE report_date = :d AND shift_code = :s""", {"d": d, "s": code})
    unit_rows = _rows(pg, f"""SELECT unit_id, {", ".join(UNIT_FIELDS)}, run_hours FROM minehub.dsr_unit_shift
                               WHERE report_date = :d AND shift_code = :s""", {"d": d, "s": code})
    mats = _rows(pg, """SELECT unit_id, column_code, qty FROM minehub.dsr_material
                         WHERE report_date = :d AND shift_code = :s""", {"d": d, "s": code})
    losses = _rows(pg, """SELECT unit_id, column_code, hours FROM minehub.dsr_loss
                           WHERE report_date = :d AND shift_code = :s""", {"d": d, "s": code})
    last = _rows(pg, """SELECT entry_id, entry_date FROM minehub.dsr_log
                         WHERE report_date = :d AND shift_code = :s ORDER BY entry_date DESC LIMIT 1""",
                 {"d": d, "s": code})
    filed = [r["shift_code"] for r in _rows(pg, """SELECT shift_code FROM minehub.dsr_report WHERE report_date = :d""", {"d": d})]
    return {
        "date": d.isoformat(),
        "shift": code,
        "shifts": [{**x, "filed": x["code"] in filed} for x in all_shifts],
        # A filed report keeps the length it was filed under; a new one takes the calendar's.
        "shift_hours": _f(rep[0]["shift_hours"]) if rep else s["hours"],
        "entered": bool(rep or unit_rows),
        "report": {"shift_incharge": rep[0]["shift_incharge"] if rep else None,
                   "remarks": rep[0]["remarks"] if rep else None},
        # The sheet's REMARKS:- line, the same under every shift (migration 162).
        "fixed_remark": fixed_remark(pg),
        "last_edited_by": last[0]["entry_id"] if last else None,
        "last_edited_at": last[0]["entry_date"].isoformat() if last else None,
        "units": units(pg, d, code),
        "material_columns": material_columns(pg),
        "loss_columns": loss_columns(pg, d),
        "rows": [{k: (_f(v) if isinstance(v, Decimal) else v) for k, v in r.items()} for r in unit_rows],
        "materials": [{"unit_id": r["unit_id"], "code": r["column_code"], "qty": _f(r["qty"])} for r in mats],
        "losses": [{"unit_id": r["unit_id"], "code": r["column_code"], "hours": _f(r["hours"])} for r in losses],
        "prev_cmr": {str(k): v for k, v in _prev_cmr(pg, d, code, [x["code"] for x in all_shifts]).items()},
        "suggest": _suggest(pg, d),
        "locations_fixed": has_locations(pg),
        "limits": {"max_qty": MAX_QTY, "tolerance": TOLERANCE, "meter_jump_warn": METER_JUMP_WARN},
    }


def _log(pg: Session, d: date | None, code: str | None, unit: int | None,
         field: str, action: str, old: Any, new: Any, actor: str) -> None:
    pg.execute(text("""
        INSERT INTO minehub.dsr_log (report_date, shift_code, unit_id, field, action, old_value, new_value, entry_id)
        VALUES (:d, :s, :u, :f, :a, :o, :n, :e)"""),
        {"d": d, "s": code, "u": unit, "f": field, "a": action,
         "o": None if old is None else str(old), "n": None if new is None else str(new), "e": actor})


def _clean(v: Any) -> str | None:
    if v is None:
        return None
    s = " ".join(str(v).split())
    return s or None


def _num(v: Any, what: str, lo: float, hi: float, dp: int, problems: list[str]) -> tuple[bool, float | None]:
    """(ok, value) for a typed number; None clears it."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return True, None
    try:
        x = float(v)
    except (TypeError, ValueError):
        problems.append(f"{what}: {v!r} is not a number.")
        return False, None
    if x != x or x < lo or x > hi:
        problems.append(f"{what}: must be from {lo:g} to {hi:g}.")
        return False, None
    return True, round(x, dp)


def _act(old: Any, new: Any) -> str:
    return "INSERT" if old is None else "DELETE" if new is None else "UPDATE"


def save(pg: Session, d: date, code: str, body: dict, actor: str) -> dict:
    """Apply `body` = {report: {shift_incharge, remarks}?,
                       units: [{unit_id, <any of party omr cmr location work_type remark>}],
                       materials: [{unit_id, code, qty|null}],
                       losses: [{unit_id, code, hours|null}]}
    to one shift. A field left out is left alone; null clears it."""
    _require_ready(pg)
    problems: list[str] = []
    if not actor:
        problems.append("The save has no signed-in author.")
    if d > _today():
        problems.append("The date is in the future.")
    s = _shift(pg, d, code)
    rep_in = body.get("report")
    units_in = body.get("units") or []
    mats_in = body.get("materials") or []
    loss_in = body.get("losses") or []
    if not all(isinstance(x, list) for x in (units_in, mats_in, loss_in)) or (rep_in is not None and not isinstance(rep_in, dict)):
        raise DsrError(["The edits are not in the expected shape."])

    known = {u["unit_id"]: u for u in units(pg, d, code, include_inactive=True)}
    mcols = {c["code"]: c for c in material_columns(pg)}
    lcols = {c["code"]: c["label"] for c in loss_columns(pg, d)}
    stored_rep = (_rows(pg, """SELECT shift_hours, shift_incharge, remarks FROM minehub.dsr_report
                                WHERE report_date = :d AND shift_code = :s""", {"d": d, "s": code}) or [None])[0]
    shift_hours = _f(stored_rep["shift_hours"]) if stored_rep else s["hours"]
    stored_u = {r["unit_id"]: r for r in _rows(pg, f"""SELECT unit_id, {", ".join(UNIT_FIELDS)} FROM minehub.dsr_unit_shift
                                                       WHERE report_date = :d AND shift_code = :s""", {"d": d, "s": code})}
    stored_m = {(r["unit_id"], r["column_code"]): _f(r["qty"]) for r in _rows(
        pg, "SELECT unit_id, column_code, qty FROM minehub.dsr_material WHERE report_date = :d AND shift_code = :s", {"d": d, "s": code})}
    stored_l = {(r["unit_id"], r["column_code"]): _f(r["hours"]) for r in _rows(
        pg, "SELECT unit_id, column_code, hours FROM minehub.dsr_loss WHERE report_date = :d AND shift_code = :s", {"d": d, "s": code})}

    def uname(uid: int) -> str:
        u = known[uid]
        if u["party"] and u["section"] == "EQUIPMENT":
            return "%s (%s)" % (u["name"], u["party"])
        return u["name"]

    def unit_id(v: Any) -> int | None:
        try:
            i = int(v)
        except (TypeError, ValueError):
            problems.append(f"Unknown machine {v!r}.")
            return None
        if i not in known:
            problems.append(f"Unknown machine {v!r}.")
            return None
        return i

    # ── report header ──
    new_rep = None
    if rep_in is not None:
        inch = _clean(rep_in.get("shift_incharge"))
        raw_rem = rep_in.get("remarks")
        rem = (str(raw_rem).strip() or None) if raw_rem is not None else None
        if inch and len(inch) > 120:
            problems.append("The shift incharge's name is longer than 120 characters.")
        if rem and len(rem) > 4000:
            problems.append("The remarks are longer than 4,000 characters.")
        new_rep = {"shift_incharge": inch if "shift_incharge" in rep_in else (stored_rep or {}).get("shift_incharge"),
                   "remarks": rem if "remarks" in rep_in else (stored_rep or {}).get("remarks")}

    # ── unit fields ──
    # With migration 153 a location must be a name on the report's list; it is
    # stored as the list spells it. A retired name already filed may stay.
    loc_names = {x["name"].lower(): x["name"] for x in locations(pg)} if has_locations(pg) else None
    new_u: dict[int, dict] = {}
    for x in units_in:
        uid = unit_id(x.get("unit_id"))
        if uid is None:
            continue
        cur = dict(stored_u.get(uid) or {f: None for f in UNIT_FIELDS})
        cur = {f: (_f(v) if isinstance(v, Decimal) else v) for f, v in cur.items() if f in UNIT_FIELDS}
        for f in UNIT_FIELDS:
            if f not in x:
                continue
            if f in ("omr", "cmr"):
                ok, v = _num(x[f], f"{uname(uid)} · {f.upper()}", 0, MAX_METER, 1, problems)
                if ok:
                    cur[f] = v
            else:
                v = _clean(x[f]) if f != "remark" else ((str(x[f]).strip() or None) if x[f] is not None else None)
                if v and len(v) > TEXT_LIMITS[f]:
                    problems.append(f"{uname(uid)} · {f.replace('_', ' ')}: longer than {TEXT_LIMITS[f]} characters.")
                    continue
                if f == "location" and v and loc_names is not None:
                    was = (stored_u.get(uid) or {}).get("location")
                    if v.lower() in loc_names:
                        v = loc_names[v.lower()]
                    elif not (was and was.lower() == v.lower()):
                        problems.append(f"{uname(uid)} · location: {v!r} is not on the list of locations.")
                        continue
                cur[f] = v
        new_u[uid] = cur

    # ── material and loss cells ──
    new_m: dict[tuple[int, str], float | None] = {}
    for x in mats_in:
        uid = unit_id(x.get("unit_id"))
        c = x.get("code")
        if uid is None:
            continue
        col = mcols.get(c)
        sec = known[uid]["section"]
        if not col or not (col["for_equipment"] if sec == "EQUIPMENT" else col["for_dumper"]):
            problems.append(f"{uname(uid)}: unknown material column {c!r}.")
            continue
        ok, v = _num(x.get("qty"), f"{uname(uid)} · {col['label']}", 0, MAX_QTY, 2, problems)
        if ok:
            new_m[(uid, c)] = v
    new_l: dict[tuple[int, str], float | None] = {}
    for x in loss_in:
        uid = unit_id(x.get("unit_id"))
        c = x.get("code")
        if uid is None:
            continue
        if c not in lcols or known[uid]["section"] != "EQUIPMENT":
            problems.append(f"{uname(uid)}: unknown loss head {c!r}.")
            continue
        ok, v = _num(x.get("hours"), f"{uname(uid)} · {lcols[c]}", 0, 24, 2, problems)
        if ok:
            new_l[(uid, c)] = v

    # ── the sheet's arithmetic, on what the shift will hold after the save ──
    warnings: list[str] = []
    touched = set(new_u) | {k[0] for k in new_m} | {k[0] for k in new_l}
    for uid in touched:
        row = new_u.get(uid) or {f: (_f(v) if isinstance(v, Decimal) else v) for f, v in (stored_u.get(uid) or {}).items() if f in UNIT_FIELDS}
        omr, cmr = row.get("omr"), row.get("cmr")
        run = (cmr - omr) if omr is not None and cmr is not None else None
        if run is not None and run < 0:
            problems.append(f"{uname(uid)}: CMR {cmr:g} is below OMR {omr:g}.")
            continue
        if run is not None and run > shift_hours + TOLERANCE:
            problems.append(f"{uname(uid)}: ran {run:g} h by the meter, longer than the {shift_hours:g}-hour shift.")
        if known[uid]["section"] != "EQUIPMENT":
            continue
        loss = {c: v for (u, c), v in stored_l.items() if u == uid}
        loss.update({c: v for (u, c), v in new_l.items() if u == uid})
        tot = sum(v for v in loss.values() if v is not None)
        if tot > shift_hours + TOLERANCE:
            problems.append(f"{uname(uid)}: loss hours add up to {tot:g}, longer than the {shift_hours:g}-hour shift.")
        elif run is not None and abs((shift_hours - run) - tot) > TOLERANCE and (tot > 0 or run < shift_hours):
            warnings.append(f"{uname(uid)}: deviation is {shift_hours - run:g} h but the loss heads add up to {tot:g} h.")
    if problems:
        raise DsrError(problems)

    # ── write: the report row first (everything hangs off it) ──
    changed = 0
    if stored_rep is None and (new_rep or new_u or new_m or new_l):
        pg.execute(text("""INSERT INTO minehub.dsr_report (report_date, shift_code, shift_hours, entry_id, updated_by)
                           VALUES (:d, :s, :h, :e, :e)"""), {"d": d, "s": code, "h": shift_hours, "e": actor})
        stored_rep = {"shift_incharge": None, "remarks": None}
    if new_rep:
        for f, label in (("shift_incharge", "INCHARGE"), ("remarks", "REMARKS")):
            if new_rep[f] != stored_rep.get(f):
                changed += 1
                _log(pg, d, code, None, label, _act(stored_rep.get(f), new_rep[f]), stored_rep.get(f), new_rep[f], actor)
        pg.execute(text("""UPDATE minehub.dsr_report SET shift_incharge = :i, remarks = :r, updated_at = now(), updated_by = :e
                            WHERE report_date = :d AND shift_code = :s"""),
                   {"i": new_rep["shift_incharge"], "r": new_rep["remarks"], "e": actor, "d": d, "s": code})

    def ensure_unit_row(uid: int) -> None:
        if uid not in stored_u:
            pg.execute(text("""INSERT INTO minehub.dsr_unit_shift (report_date, shift_code, unit_id, entry_id, updated_by)
                               VALUES (:d, :s, :u, :e, :e)"""), {"d": d, "s": code, "u": uid, "e": actor})
            stored_u[uid] = {f: None for f in UNIT_FIELDS}

    for uid, row in new_u.items():
        was = {f: (_f(v) if isinstance(v, Decimal) else v) for f, v in (stored_u.get(uid) or {f: None for f in UNIT_FIELDS}).items()
               if f in UNIT_FIELDS}
        diff = [f for f in UNIT_FIELDS if row.get(f) != was.get(f)]
        if not diff:
            continue
        ensure_unit_row(uid)
        for f in diff:
            changed += 1
            _log(pg, d, code, uid, f.upper(), _act(was.get(f), row.get(f)), was.get(f), row.get(f), actor)
        pg.execute(text(f"""UPDATE minehub.dsr_unit_shift SET {", ".join(f"{f} = :{f}" for f in UNIT_FIELDS)},
                                   updated_at = now(), updated_by = :e
                             WHERE report_date = :d AND shift_code = :s AND unit_id = :u"""),
                   {**{f: row.get(f) for f in UNIT_FIELDS}, "e": actor, "d": d, "s": code, "u": uid})

    for table, col, new, stored, tag in (("dsr_material", "qty", new_m, stored_m, "MAT"),
                                         ("dsr_loss", "hours", new_l, stored_l, "LOSS")):
        for (uid, c), v in new.items():
            old = stored.get((uid, c))
            if old == v:
                continue
            changed += 1
            p = {"d": d, "s": code, "u": uid, "c": c, "v": v, "e": actor}
            if v is None:
                pg.execute(text(f"DELETE FROM minehub.{table} WHERE report_date = :d AND shift_code = :s AND unit_id = :u AND column_code = :c"), p)
            elif old is None:
                ensure_unit_row(uid)
                pg.execute(text(f"""INSERT INTO minehub.{table} (report_date, shift_code, unit_id, column_code, {col}, entry_id, updated_by)
                                    VALUES (:d, :s, :u, :c, :v, :e, :e)"""), p)
            else:
                pg.execute(text(f"""UPDATE minehub.{table} SET {col} = :v, updated_at = now(), updated_by = :e
                                     WHERE report_date = :d AND shift_code = :s AND unit_id = :u AND column_code = :c"""), p)
            _log(pg, d, code, uid, f"{tag}:{c}", _act(old, v), old, v, actor)

    # A unit row left with nothing on it is removed, so "entered" stays honest.
    pg.execute(text("""
        DELETE FROM minehub.dsr_unit_shift s
         WHERE s.report_date = :d AND s.shift_code = :c
           AND s.party IS NULL AND s.omr IS NULL AND s.cmr IS NULL AND s.location IS NULL
           AND s.work_type IS NULL AND s.remark IS NULL
           AND NOT EXISTS (SELECT 1 FROM minehub.dsr_material m WHERE (m.report_date, m.shift_code, m.unit_id) = (s.report_date, s.shift_code, s.unit_id))
           AND NOT EXISTS (SELECT 1 FROM minehub.dsr_loss l WHERE (l.report_date, l.shift_code, l.unit_id) = (s.report_date, s.shift_code, s.unit_id))"""),
        {"d": d, "c": code})
    return {"action": "saved" if changed else "unchanged", "changes": changed, "warnings": warnings}


def history(pg: Session, d: date, code: str, limit: int) -> list[dict]:
    _require_ready(pg)
    return [{**r, "entry_date": r["entry_date"].isoformat() if r["entry_date"] else None} for r in _rows(pg, f"""
        SELECT COALESCE(m.label, u.name) AS unit_name, COALESCE(m.owner, u.party) AS party,
               l.field, l.action, l.old_value, l.new_value, l.entry_id, l.entry_date
          FROM minehub.dsr_log l LEFT JOIN minehub.dsr_unit u ON u.unit_id = l.unit_id
          LEFT JOIN ({_ASSET_SQL}) m ON m.asset_id = u.asset_id
         WHERE l.report_date = :d AND l.shift_code = :s
         ORDER BY l.entry_date DESC, l.log_id DESC LIMIT :n""", {"d": d, "s": code, "n": limit})]


# ── the machine list (dsr.manage) ───────────────────────────────────────────
def _unit_problems(pg: Session, body: dict, unit: int | None) -> tuple[dict, list[str]]:
    problems: list[str] = []
    out: dict[str, Any] = {}
    if "section" in body:
        if body["section"] not in ("EQUIPMENT", "DUMPER"):
            problems.append("Section must be EQUIPMENT or DUMPER.")
        out["section"] = body["section"]
    for f, n in (("name", 80), ("party", 60), ("name_shift_log", 80)):
        if f in body:
            v = _clean(body[f])
            if f == "name" and not v:
                problems.append("A machine needs a name.")
            if v and len(v) > n:
                problems.append(f"{f.replace('_', ' ').capitalize()} is longer than {n} characters.")
            out[f] = v
    if "sort_order" in body:
        try:
            out["sort_order"] = int(body["sort_order"])
        except (TypeError, ValueError):
            problems.append("Order must be a whole number.")
    if "is_active" in body:
        out["is_active"] = bool(body["is_active"])
    if body.get("asset_id") not in (None, ""):
        a = _master_machine(pg, body["asset_id"])
        if a is None:
            problems.append("Pick the machine from the Equipment master.")
        else:
            if a["status"] in stages.retired(pg):
                problems.append(f"{a['label']} is {a['status'].lower()} in the Equipment master and cannot go on the sheet.")
            other = _rows(pg, """SELECT name, section FROM minehub.dsr_unit
                                  WHERE asset_id = :a AND is_active AND unit_id IS DISTINCT FROM :u""",
                          {"a": a["asset_id"], "u": unit})
            if other:
                problems.append(f"{a['label']} is already on the sheet as {other[0]['name']} "
                                f"({'Dumpers' if other[0]['section'] == 'DUMPER' else 'Equipment'}).")
            out["asset_id"] = a["asset_id"]
            out["_asset"] = a
    return out, problems


def add_unit(pg: Session, body: dict, actor: str) -> dict:
    _require_ready(pg)
    vals, problems = _unit_problems(pg, body, None)
    a = vals.pop("_asset", None)
    if body.get("asset_id") in (None, ""):
        problems.append("Pick the machine from the Equipment master. A machine that is not there "
                        "must be registered in Equipment 360 first.")
    if a is not None:
        # The name and party ARE the master's (read live by units()); the copy
        # kept here is only a fallback should the link ever be lost.
        vals["name"] = (a["label"] or "")[:80]
        vals["party"] = (a["owner"] or "")[:60] or None
    if not vals.get("name") or not vals.get("section"):
        problems.append("A machine needs a section and a name.")
    if not actor:
        problems.append("The change has no signed-in author.")
    if problems:
        raise DsrError(problems)
    so = vals.get("sort_order")
    if so is None:
        so = (pg.execute(text("SELECT COALESCE(max(sort_order), 0) + 10 FROM minehub.dsr_unit WHERE section = :s"),
                         {"s": vals["section"]}).scalar_one())
    dup = _rows(pg, """SELECT unit_id FROM minehub.dsr_unit WHERE asset_id = :a AND NOT is_active""",
                {"a": vals.get("asset_id")})
    if dup:
        raise DsrError([f"{vals['name']} is already on the list (retired — bring it back instead)."])
    uid = pg.execute(text("""
        INSERT INTO minehub.dsr_unit (section, party, name, name_shift_log, sort_order, asset_id, entry_id, updated_by)
        VALUES (:sec, :p, :n, :l, :so, :a, :e, :e) RETURNING unit_id"""),
        {"sec": vals["section"], "p": vals.get("party"), "n": vals["name"], "l": vals.get("name_shift_log"),
         "so": so, "a": vals.get("asset_id"), "e": actor}).scalar_one()
    _link(pg, uid)
    _log(pg, None, None, uid, "UNIT", "INSERT", None,
         f"{vals['section']} · {vals.get('party') or '—'} · {vals['name']} · {a['asset_ref'] if a else '—'}", actor)
    return {"unit_id": uid}


def update_unit(pg: Session, uid: int, body: dict, actor: str) -> dict:
    _require_ready(pg)
    cur = _rows(pg, "SELECT * FROM minehub.dsr_unit WHERE unit_id = :u", {"u": uid})
    if not cur:
        raise DsrError(["Unknown machine."])
    vals, problems = _unit_problems(pg, body, uid)
    a = vals.pop("_asset", None)
    vals.pop("section", None)   # a machine does not change block; retire it and add it to the other
    if a is not None or cur[0]["asset_id"] is not None:
        # A linked row takes its name and party from the Equipment master only.
        vals.pop("name", None)
        vals.pop("party", None)
        if a is not None:
            vals["name"] = (a["label"] or "")[:80]
            vals["party"] = (a["owner"] or "")[:60] or None
    if "asset_id" in body and body["asset_id"] in (None, ""):
        problems.append("A machine stays linked to the Equipment master; pick another machine instead.")
    if vals.get("is_active") and not cur[0]["is_active"] and not (vals.get("asset_id") or cur[0]["asset_id"]):
        problems.append("Link it to a machine in the Equipment master before bringing it back.")
    if not actor:
        problems.append("The change has no signed-in author.")
    if problems:
        raise DsrError(problems)
    diff = {k: v for k, v in vals.items() if cur[0].get(k) != v}
    if not diff:
        return {"action": "unchanged"}
    pg.execute(text(f"""UPDATE minehub.dsr_unit SET {", ".join(f"{k} = :{k}" for k in diff)}, updated_at = now(), updated_by = :e
                         WHERE unit_id = :u"""), {**diff, "e": actor, "u": uid})
    if "name_shift_log" in diff:
        _link(pg, uid)
    for k, v in diff.items():
        _log(pg, None, None, uid, f"UNIT:{k.upper()}", "UPDATE", cur[0].get(k), v, actor)
    return {"action": "saved"}


def _link(pg: Session, uid: int) -> None:
    """Tie a unit to the OEE master by its shift-log name. The Equipment master
    machine (asset_id) is picked by hand and is never overwritten here."""
    pg.execute(text("""
        UPDATE minehub.dsr_unit u
           SET oee_equip_id = (SELECT m.id FROM minehub.oee_equip_master m
                                WHERE upper(btrim(m.name_shift_log)) = upper(btrim(u.name_shift_log)) LIMIT 1)
         WHERE u.unit_id = :u"""), {"u": uid})


# ── the locations (migration 153, dsr.manage) ───────────────────────────────
def has_locations(pg: Session) -> bool:
    return pg.execute(text("SELECT to_regclass('minehub.dsr_location') IS NOT NULL")).scalar_one()


def locations(pg: Session, include_inactive: bool = False) -> list[dict]:
    if not has_locations(pg):
        return []
    return _rows(pg, f"""SELECT location_id, name, sort_order, is_active FROM minehub.dsr_location
                          {"" if include_inactive else "WHERE is_active"} ORDER BY sort_order, name""")


def _location_problems(body: dict) -> tuple[dict, list[str]]:
    problems: list[str] = []
    out: dict[str, Any] = {}
    if "name" in body:
        v = _clean(body["name"])
        if not v:
            problems.append("A location needs a name.")
        elif len(v) > TEXT_LIMITS["location"]:
            problems.append(f"A location name is at most {TEXT_LIMITS['location']} characters.")
        out["name"] = v
    if "sort_order" in body:
        try:
            out["sort_order"] = int(body["sort_order"])
        except (TypeError, ValueError):
            problems.append("Order must be a whole number.")
    if "is_active" in body:
        out["is_active"] = bool(body["is_active"])
    return out, problems


def _require_locations(pg: Session) -> None:
    if not has_locations(pg):
        raise DsrError(["The list of locations is not set up yet (migration 153 has not been applied)."])


def add_location(pg: Session, body: dict, actor: str) -> dict:
    _require_locations(pg)
    vals, problems = _location_problems(body)
    if not vals.get("name") and "A location needs a name." not in problems:
        problems.append("A location needs a name.")
    if not actor:
        problems.append("The change has no signed-in author.")
    if problems:
        raise DsrError(problems)
    dup = _rows(pg, "SELECT is_active FROM minehub.dsr_location WHERE lower(btrim(name)) = lower(btrim(:n))",
                {"n": vals["name"]})
    if dup:
        raise DsrError([f"{vals['name']} is already on the list"
                        f"{'' if dup[0]['is_active'] else ' (retired — bring it back instead)'}."])
    so = vals.get("sort_order")
    if so is None:
        so = pg.execute(text("SELECT COALESCE(max(sort_order), 0) + 10 FROM minehub.dsr_location")).scalar_one()
    lid = pg.execute(text("""INSERT INTO minehub.dsr_location (name, sort_order, entry_id, updated_by)
                             VALUES (:n, :so, :e, :e) RETURNING location_id"""),
                     {"n": vals["name"], "so": so, "e": actor}).scalar_one()
    _log(pg, None, None, None, "LOCATION", "INSERT", None, vals["name"], actor)
    return {"location_id": lid}


def update_location(pg: Session, lid: int, body: dict, actor: str) -> dict:
    """Rename, reorder, retire or bring back. A rename changes the name offered
    from now on; shifts already filed keep the name they were filed with."""
    _require_locations(pg)
    cur = _rows(pg, "SELECT * FROM minehub.dsr_location WHERE location_id = :i", {"i": lid})
    if not cur:
        raise DsrError(["Unknown location."])
    vals, problems = _location_problems(body)
    if not actor:
        problems.append("The change has no signed-in author.")
    if vals.get("name") and _rows(pg, """SELECT 1 FROM minehub.dsr_location
                                          WHERE lower(btrim(name)) = lower(btrim(:n)) AND location_id <> :i""",
                                  {"n": vals["name"], "i": lid}):
        problems.append(f"{vals['name']} is already on the list.")
    if problems:
        raise DsrError(problems)
    diff = {k: v for k, v in vals.items() if cur[0].get(k) != v}
    if not diff:
        return {"action": "unchanged"}
    sets = ", ".join(f"{k} = :{k}" for k in diff)
    pg.execute(text(f"""UPDATE minehub.dsr_location SET {sets}, updated_at = now(), updated_by = :e
                         WHERE location_id = :i"""), {**diff, "e": actor, "i": lid})
    for k, v in diff.items():
        _log(pg, None, None, None, f"LOCATION:{k}", "UPDATE", f"{cur[0]['name']}: {cur[0].get(k)}", v, actor)
    return {"action": "saved"}


# ── the sheet's fixed remark (migration 162, dsr.manage) ────────────────────
def fixed_remark(pg: Session) -> str | None:
    if not pg.execute(text("SELECT to_regclass('minehub.dsr_setting') IS NOT NULL")).scalar_one():
        return None
    return pg.execute(text("SELECT value FROM minehub.dsr_setting WHERE setting_key = 'fixed_remark'")).scalar()


def set_fixed_remark(pg: Session, body: dict, actor: str) -> dict:
    if not pg.execute(text("SELECT to_regclass('minehub.dsr_setting') IS NOT NULL")).scalar_one():
        raise DsrError(["The fixed remark is not set up yet (migration 162 has not been applied)."])
    v = _clean(body.get("value"))
    problems = []
    if not v:
        problems.append("The remark cannot be empty.")
    elif len(v) > 4000:
        problems.append("The remark is longer than 4,000 characters.")
    if not actor:
        problems.append("The change has no signed-in author.")
    if problems:
        raise DsrError(problems)
    was = fixed_remark(pg)
    if was == v:
        return {"action": "unchanged"}
    pg.execute(text("""INSERT INTO minehub.dsr_setting (setting_key, value, entry_id, updated_by)
                       VALUES ('fixed_remark', :v, :e, :e)
                       ON CONFLICT (setting_key) DO UPDATE SET value = :v, updated_at = now(), updated_by = :e"""),
               {"v": v, "e": actor})
    _log(pg, None, None, None, "FIXED_REMARK", "UPDATE" if was is not None else "INSERT", was, v, actor)
    return {"action": "saved"}


# ── the Equipment master (Equipment 360) ────────────────────────────────────
# The portal's own rule for a machine that has left the fleet for good
# (productivity.py, workforce.py): it cannot be put on the sheet.
# The fallback since migration 206. The live answer is whichever stages the
# mine has left out of the fleet -- stages.retired(pg).
RETIRED_ASSET_STATUS = ("DISPOSED", "SCRAPPED", "CANNIBALISED")

_ASSET_SQL = """
    SELECT a.asset_id, a.asset_ref, a.fleet_code, a.nickname, a.registration_no, a.status, a.ownership,
           t.name AS type_name,
           COALESCE(NULLIF(btrim(a.nickname), ''), a.fleet_code) AS label,
           -- The party the sheet prints: a hired machine's owner (the contractor),
           -- otherwise the Supplier set in Equipment 360.
           COALESCE(CASE WHEN a.ownership = 'HIRED' THEN p.display_name END,
                    sp.display_name, p.display_name,
                    CASE WHEN a.ownership = 'OWN' THEN 'BAL' END) AS owner
      FROM minehub.asset a
      LEFT JOIN minehub.asset_type t ON t.asset_type_id = a.asset_type_id
      LEFT JOIN minehub.party p      ON p.party_id = a.owner_party_id
      LEFT JOIN minehub.party sp     ON sp.party_id = a.supplier_party_id"""


def _master_machine(pg: Session, asset_id: Any) -> dict | None:
    try:
        aid = int(asset_id)
    except (TypeError, ValueError):
        return None
    r = _rows(pg, _ASSET_SQL + " WHERE a.asset_id = :a", {"a": aid})
    return r[0] if r else None


def master_machines(pg: Session) -> list[dict]:
    """Every machine in the Equipment master, with the sheet row it is on (if
    any). The picker offers the ones still in the fleet and not yet on the sheet."""
    retired = stages.retired(pg)   # once, not once per machine
    rows = _rows(pg, _ASSET_SQL + " ORDER BY t.name NULLS LAST, label")
    on = {r["asset_id"]: r for r in _rows(pg, """SELECT asset_id, unit_id, name, section FROM minehub.dsr_unit
                                                  WHERE asset_id IS NOT NULL AND is_active""")}
    for r in rows:
        u = on.get(r["asset_id"])
        r["in_fleet"] = r["status"] not in retired
        r["on_sheet"] = {"unit_id": u["unit_id"], "name": u["name"], "section": u["section"]} if u else None
    return rows
