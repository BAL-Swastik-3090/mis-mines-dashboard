"""A machine blocked from its planned material, and the loss that causes.

WHY THIS EXISTS. When mining restriction stops ore at the face, the mine puts
the ore-earmarked excavator onto OB rather than leave it standing. The Daily
Shift Report cannot record that: its identity is

    shift hours - run hours = deviation = the sum of the loss heads

so a loss hour is NON-RUNNING time by definition, and a machine that ran all
shift on OB has nothing to book. The hours are therefore invisible to
lcm.py, which allocates the ore deviation pro-rata on booked hours --
so the shortfall they caused is spread over the heads that DID book hours,
most of which are Controllable, while mining restriction is not.

WHAT THIS MODULE DOES NOT DO. It does not reassign the machine. Moving it to
OB in oee_equip_exc_plan deletes the loss rather than recording it: the ore
deviation is tonnage and does not shrink, so only ore_factor's denominator
does, every surviving ore head is overstated, and the restriction vanishes
because the machine is no longer an ore machine. The plan states INTENT, and
plan-versus-actual only works while the plan stays the plan.

── THE DECLARATION AND THE EVIDENCE ARE SEPARATE, ON PURPOSE ───────────────
equipment_diversion holds the DECLARATION: this machine, nominally ore, is
working OB from this date, for this reason. It holds no hours.

The hours are the Daily Shift Report's, read here at query time. Only shifts
inside the window where the machine actually moved the other material are
charged. A day inside the window when it did dig ore costs nothing. If the
declaration and the shift report disagree, the shift report wins and the
disagreement is visible -- which is the point. A stored hour figure would
freeze a guess; a derived one cannot drift from the evidence.

── ANY WORK THAT IS NOT THE PLANNED WORK COUNTS ───────────────────────────
Migration 246. A machine blocked from ore does not reliably go onto OB -- it
goes onto whatever work exists, and on 15-17 December 2026 both ore machines
went onto SILT. Charging only the one material the declaration named found
zero hours across nine diverted shifts. The planned side is what the loss
belongs to; everything else is evidence of not digging it.

── MIXED SHIFTS ARE APPORTIONED BY TONNAGE ────────────────────────────────
A shift where the machine moved some ore AND some of anything else is charged
in proportion:

    charged hours = run hours x non-planned qty / (non-planned + planned)

All-or-nothing was the alternative and is worse in both directions. Requiring
zero ore lets one token ore trip erase an otherwise diverted shift; charging
the whole shift regardless overstates a machine that did most of its work on
ore. The proportion subsumes both: a shift with no ore charges in full, a
shift with no OB charges nothing, and the in-between is the in-between.

── RUN HOURS ARE CAPPED AT THE SHIFT ──────────────────────────────────────
dsr_unit_shift.run_hours is CMR - OMR, and a handful of rows carry a meter
reading rather than a duration (7 rows since 1 November 2026, each far above
24). Capping at dsr_report.shift_hours for that date and shift keeps one bad
meter entry from charging a thousand hours to a loss head. The cap is the
mine's own shift length, not a constant.

── BEFORE 1 JULY 2026 THERE IS NO DAILY SHIFT REPORT ──────────────────────
The DSR starts at the cutover; earlier days live in MySQL mines_tipper_details,
which is being retired. A diversion is a forward-looking declaration, so this
reads minehub only and a window before the cutover simply finds no shifts. No
MySQL fallback is built here, deliberately.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

ORE, OB = "ORE", "OB"
MATERIALS = (ORE, OB)

# Which dsr_material columns count as which side, taken from the mine's own
# category on dsr_material_column rather than a list typed here.
#
# WHY NOT A LIST OF CODES. The first cut of this file carried
# ORE_COLUMNS = ("HG", "MG", "LG"). None of those three is a real column --
# the ore columns are ORE and LG -- so "ore moved" only ever matched LG, every
# shift that moved real ORE read as having moved none, and was charged in full
# as a diversion. November came out at 163.91 hours when the true figure was
# lower, and the test asserting "full-diversion shifts charge the whole run
# hour" passed because it was built on the same wrong list.
#
# The category is the mine's, lives in its own table, and a grade column added
# later is picked up without this file changing. That is the whole argument
# migration 206 makes about lists the mine owns.
ORE_CATEGORY = 1      # dsr_material_column.material_category_id -- ORE, LG
OB_CATEGORY = 2       # OB

FOREVER = date(9999, 12, 31)


class DiversionError(Exception):
    """Every problem with a save, not the first."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _rows(db: Session, sql: str, params: dict | None = None) -> list[dict]:
    return [dict(r._mapping) for r in db.execute(text(sql), params or {})]


# ── What the dropdown offers ────────────────────────────────────────────────
def reasons(db: Session) -> list[dict[str, Any]]:
    """The loss heads a diversion can be blamed on.

    The same list the shift report uses, so a head added there is offered here
    without this file changing, and a diverted hour lands on a head the LCM
    matrix already prints.
    """
    return _rows(db, """
        SELECT column_code, label
          FROM minehub.dsr_loss_column
         WHERE is_active
         ORDER BY sort_order, label
    """)


# ── Reading the declarations ────────────────────────────────────────────────
def listing(db: Session, open_only: bool = False) -> list[dict[str, Any]]:
    """Every declared diversion, newest window first."""
    return _rows(db, f"""
        SELECT d.diversion_id, d.equipment_name, d.nominal_material,
               d.worked_material, d.reason_column, c.label AS reason_label,
               d.from_date, d.to_date, d.remark, d.revision,
               d.entry_id, d.entry_date, d.updated_at, d.updated_by
          FROM minehub.equipment_diversion d
          LEFT JOIN minehub.dsr_loss_column c ON c.column_code = d.reason_column
         {'WHERE d.to_date IS NULL' if open_only else ''}
         ORDER BY d.from_date DESC, d.equipment_name
    """)


def for_window(db: Session, fd: date, td: date) -> list[dict[str, Any]]:
    """Declarations overlapping [fd, td] at all."""
    return _rows(db, """
        SELECT d.diversion_id, d.equipment_name, d.nominal_material,
               d.worked_material, d.reason_column, c.label AS reason_label,
               d.from_date, d.to_date
          FROM minehub.equipment_diversion d
          LEFT JOIN minehub.dsr_loss_column c ON c.column_code = d.reason_column
         WHERE d.from_date <= :td
           AND COALESCE(d.to_date, DATE '9999-12-31') >= :fd
         ORDER BY d.from_date, d.equipment_name
    """, {"fd": fd, "td": td})


# ── The hours, derived from the shift report ────────────────────────────────
_HOURS_SQL = """
WITH div AS (
    SELECT equipment_name, nominal_material, worked_material, reason_column,
           from_date, COALESCE(to_date, DATE '9999-12-31') AS to_date
      FROM minehub.equipment_diversion
     WHERE from_date <= :td
       AND COALESCE(to_date, DATE '9999-12-31') >= :fd
),
shifts AS (
    SELECT us.report_date, us.shift_code, us.unit_id,
           u.name_shift_log AS machine,
           LEAST(COALESCE(us.run_hours, 0), COALESCE(r.shift_hours, 8)) AS hrs
      FROM minehub.dsr_unit_shift us
      JOIN minehub.dsr_unit u ON u.unit_id = us.unit_id
      LEFT JOIN minehub.dsr_report r
             ON r.report_date = us.report_date AND r.shift_code = us.shift_code
     WHERE us.report_date BETWEEN :fd AND :td
),
mat AS (
    SELECT m.report_date, m.shift_code, m.unit_id,
           SUM(CASE WHEN c.material_category_id = :ore_cat THEN m.qty ELSE 0 END) AS ore_qty,
           SUM(CASE WHEN c.material_category_id = :ob_cat  THEN m.qty ELSE 0 END) AS ob_qty,
           SUM(m.qty) AS any_qty,
           -- What it actually moved, so the screen never has to guess.
           string_agg(DISTINCT m.column_code, ', ' ORDER BY m.column_code) AS moved
      FROM minehub.dsr_material m
      JOIN minehub.dsr_material_column c ON c.column_code = m.column_code
     GROUP BY m.report_date, m.shift_code, m.unit_id
),
charged AS (
    SELECT d.reason_column, d.nominal_material, d.equipment_name,
           s.report_date, s.shift_code, s.hrs, m.moved,
           -- ANY material that is not the planned one. Migration 246: a
           -- machine blocked from ore goes onto whatever work exists -- OB,
           -- silt, boulder, rehandling -- and the ore it did not dig is the
           -- same tonnage whichever it was. Keyed off the planned side only,
           -- so worked_material never enters the arithmetic.
           COALESCE(m.any_qty, 0) - CASE WHEN d.nominal_material = 'ORE'
                THEN COALESCE(m.ore_qty, 0) ELSE COALESCE(m.ob_qty, 0) END AS worked_qty,
           CASE WHEN d.nominal_material = 'ORE'
                THEN COALESCE(m.ore_qty, 0) ELSE COALESCE(m.ob_qty, 0) END AS nominal_qty
      FROM div d
      JOIN shifts s
        ON s.machine = d.equipment_name
       AND s.report_date BETWEEN d.from_date AND d.to_date
      LEFT JOIN mat m
             ON m.report_date = s.report_date
            AND m.shift_code = s.shift_code
            AND m.unit_id = s.unit_id
)
SELECT reason_column, nominal_material, equipment_name, report_date, shift_code,
       hrs, moved, worked_qty, nominal_qty,
       ROUND((hrs * worked_qty / NULLIF(worked_qty + nominal_qty, 0))::numeric, 4) AS charged_hrs
  FROM charged
 WHERE worked_qty > 0
"""


def _charged(db: Session, fd: date, td: date) -> list[dict[str, Any]]:
    return _rows(db, _HOURS_SQL,
                 {"fd": fd, "td": td,
                  "ore_cat": ORE_CATEGORY, "ob_cat": OB_CATEGORY})


def diverted_hours(db: Session, fd: date, td: date) -> dict[tuple[str, str], float]:
    """{(loss head, the material that was LOST): hours} for the window.

    Keyed on nominal_material because that is the side the loss belongs to --
    an ore machine on OB loses ORE hours. lcm.py adds these to the head's own
    booked hours, so the machine stays in its planned group and no factor moves.

    Returns {} when nothing is declared, which is the normal state.
    """
    out: dict[tuple[str, str], float] = {}
    try:
        for r in _charged(db, fd, td):
            if r["charged_hrs"] is None:
                continue
            key = (r["reason_column"], r["nominal_material"])
            out[key] = out.get(key, 0.0) + float(r["charged_hrs"])
    except Exception:
        # The LCM must still render if this table cannot be read. An empty map
        # is exactly the pre-feature behaviour, which is the safe degradation.
        logger.warning("diverted hours could not be read; the LCM will show "
                       "booked hours only", exc_info=True)
        return {}
    return {k: round(v, 2) for k, v in out.items()}


def breakdown(db: Session, fd: date, td: date) -> list[dict[str, Any]]:
    """Shift by shift, so a diverted figure can be audited rather than trusted."""
    rows = _charged(db, fd, td)
    for r in rows:
        r["hrs"] = float(r["hrs"] or 0)
        r["worked_qty"] = float(r["worked_qty"] or 0)
        r["nominal_qty"] = float(r["nominal_qty"] or 0)
        r["charged_hrs"] = round(float(r["charged_hrs"] or 0), 2)
        r["report_date"] = r["report_date"].isoformat()
        r["moved"] = r.get("moved") or ""
    rows.sort(key=lambda x: (x["report_date"], x["equipment_name"], x["shift_code"]))
    return rows


# ── Writing a declaration ───────────────────────────────────────────────────
def _validate(db: Session, p: dict, actor: str | None) -> dict:
    problems: list[str] = []
    if not actor:
        problems.append("The save has no signed-in author.")

    machine = (p.get("equipment_name") or "").strip()
    if not machine:
        problems.append("No machine was named.")
    elif not db.execute(text(
            "SELECT 1 FROM minehub.dsr_unit WHERE name_shift_log = :m"),
            {"m": machine}).first():
        problems.append(f"{machine!r} is not a machine on the shift report.")

    nominal = (p.get("nominal_material") or "").strip().upper()
    if nominal not in MATERIALS:
        problems.append(f"The planned material must be ORE or OB, not {nominal!r}.")
    # Informational since migration 246 -- what the machine actually did is
    # read from the shift report, so this is accepted blank and never governs.
    worked = (p.get("worked_material") or "").strip().upper() or None
    if worked and worked == nominal:
        problems.append("A machine working the material it is planned for is "
                        "not a diversion.")

    reason = (p.get("reason_column") or "").strip()
    if not reason:
        problems.append("No reason was chosen.")
    elif not db.execute(text(
            "SELECT 1 FROM minehub.dsr_loss_column "
            "WHERE column_code = :c AND is_active"),
            {"c": reason}).first():
        problems.append(f"{reason!r} is not an active loss head.")

    def when(key: str, required: bool) -> date | None:
        v = p.get(key)
        if v in (None, ""):
            if required:
                problems.append(f"The {key.replace('_', ' ')} is missing.")
            return None
        try:
            return date.fromisoformat(str(v)[:10])
        except ValueError:
            problems.append(f"The {key.replace('_', ' ')} is not a date.")
            return None

    fd, td = when("from_date", True), when("to_date", False)
    if fd and td and td < fd:
        problems.append("The window ends before it starts.")
    if fd and fd > date.today():
        problems.append("A diversion cannot be declared for a future date.")

    if problems:
        raise DiversionError(problems)
    return {"equipment_name": machine, "nominal_material": nominal,
            "worked_material": worked, "reason_column": reason,
            "from_date": fd, "to_date": td,
            "remark": (p.get("remark") or "").strip() or None}


def _overlaps(db: Session, machine: str, fd: date, td: date | None,
              ignore_id: int | None) -> dict | None:
    return (_rows(db, """
        SELECT diversion_id, from_date, to_date
          FROM minehub.equipment_diversion
         WHERE equipment_name = :m
           AND (CAST(:ignore AS bigint) IS NULL OR diversion_id <> :ignore)
           AND from_date <= :td
           AND COALESCE(to_date, DATE '9999-12-31') >= :fd
         LIMIT 1
    """, {"m": machine, "fd": fd, "td": td or FOREVER, "ignore": ignore_id}) or [None])[0]


def save(db: Session, payload: dict, actor: str | None,
         diversion_id: int | None = None) -> dict[str, Any]:
    """Declare a diversion, or correct one already declared.

    The database refuses overlapping windows for one machine outright; this
    checks first only so the screen can say WHICH window it clashes with
    instead of surfacing a constraint name.
    """
    v = _validate(db, payload, actor)

    clash = _overlaps(db, v["equipment_name"], v["from_date"], v["to_date"], diversion_id)
    if clash:
        raise DiversionError([
            f"{v['equipment_name']} is already declared diverted from "
            f"{clash['from_date']} to {clash['to_date'] or 'now (still open)'}. "
            "Close that window before opening another."])

    if diversion_id is None:
        row = _rows(db, """
            INSERT INTO minehub.equipment_diversion
                   (equipment_name, nominal_material, worked_material,
                    reason_column, from_date, to_date, remark, entry_id)
            VALUES (:equipment_name, :nominal_material, :worked_material,
                    :reason_column, :from_date, :to_date, :remark, :actor)
            RETURNING diversion_id, revision
        """, v | {"actor": actor})[0]
        _log(db, row["diversion_id"], "ADD", v["equipment_name"], None,
             v["reason_column"], None, v["from_date"], None, v["to_date"],
             row["revision"], actor)
    else:
        old = (_rows(db, "SELECT * FROM minehub.equipment_diversion "
                         "WHERE diversion_id = :i", {"i": diversion_id}) or [None])[0]
        if old is None:
            raise DiversionError([f"There is no diversion {diversion_id}."])
        row = _rows(db, """
            UPDATE minehub.equipment_diversion
               SET equipment_name = :equipment_name,
                   nominal_material = :nominal_material,
                   worked_material = :worked_material,
                   reason_column = :reason_column,
                   from_date = :from_date, to_date = :to_date, remark = :remark,
                   updated_at = now(), updated_by = :actor,
                   revision = revision + 1
             WHERE diversion_id = :i
            RETURNING diversion_id, revision
        """, v | {"actor": actor, "i": diversion_id})[0]
        _log(db, diversion_id, "CHANGE", v["equipment_name"],
             old["reason_column"], v["reason_column"],
             old["from_date"], v["from_date"], old["to_date"], v["to_date"],
             row["revision"], actor)

    db.commit()
    return {"diversion_id": row["diversion_id"], "revision": row["revision"]}


def close(db: Session, diversion_id: int, to_date: date, actor: str | None) -> dict:
    """The restriction lifted. Shut the window; the hours already charged stand."""
    if not actor:
        raise DiversionError(["The save has no signed-in author."])
    old = (_rows(db, "SELECT * FROM minehub.equipment_diversion "
                     "WHERE diversion_id = :i", {"i": diversion_id}) or [None])[0]
    if old is None:
        raise DiversionError([f"There is no diversion {diversion_id}."])
    if to_date < old["from_date"]:
        raise DiversionError(["The window would end before it starts."])
    row = _rows(db, """
        UPDATE minehub.equipment_diversion
           SET to_date = :td, updated_at = now(), updated_by = :actor,
               revision = revision + 1
         WHERE diversion_id = :i
        RETURNING revision
    """, {"td": to_date, "actor": actor, "i": diversion_id})[0]
    _log(db, diversion_id, "CHANGE", old["equipment_name"],
         old["reason_column"], old["reason_column"],
         old["from_date"], old["from_date"], old["to_date"], to_date,
         row["revision"], actor)
    db.commit()
    return {"diversion_id": diversion_id, "revision": row["revision"]}


def remove(db: Session, diversion_id: int, actor: str | None) -> dict:
    """Declared in error. The history row keeps what it said."""
    if not actor:
        raise DiversionError(["The save has no signed-in author."])
    old = (_rows(db, "SELECT * FROM minehub.equipment_diversion "
                     "WHERE diversion_id = :i", {"i": diversion_id}) or [None])[0]
    if old is None:
        raise DiversionError([f"There is no diversion {diversion_id}."])
    _log(db, diversion_id, "REMOVE", old["equipment_name"],
         old["reason_column"], None, old["from_date"], None,
         old["to_date"], None, old["revision"], actor)
    db.execute(text("DELETE FROM minehub.equipment_diversion WHERE diversion_id = :i"),
               {"i": diversion_id})
    db.commit()
    return {"diversion_id": diversion_id, "removed": True}


def _log(db: Session, diversion_id: int, action: str, machine: str,
         old_reason, new_reason, old_from, new_from, old_to, new_to,
         revision: int, actor: str | None) -> None:
    db.execute(text("""
        INSERT INTO minehub.equipment_diversion_hist
               (diversion_id, action, equipment_name, old_reason, new_reason,
                old_from_date, new_from_date, old_to_date, new_to_date,
                revision, entry_id)
        VALUES (:i, :a, :m, :orn, :nrn, :of, :nf, :ot, :nt, :rev, :actor)
    """), {"i": diversion_id, "a": action, "m": machine,
           "orn": old_reason, "nrn": new_reason, "of": old_from, "nf": new_from,
           "ot": old_to, "nt": new_to, "rev": revision, "actor": actor})


def history(db: Session, diversion_id: int) -> list[dict[str, Any]]:
    return _rows(db, """
        SELECT action, equipment_name, old_reason, new_reason,
               old_from_date, new_from_date, old_to_date, new_to_date,
               revision, entry_id, entry_date
          FROM minehub.equipment_diversion_hist
         WHERE diversion_id = :i
         ORDER BY entry_date DESC
    """, {"i": diversion_id})


def hours_detached(fd: date, td: date) -> dict[tuple[str, str], float]:
    """diverted_hours() on a session of its own, and never raising.

    Same argument as equipment_plan.resolve_detached: the LCM is built on the
    MySQL session, and threading a second dependency down to it would touch the
    router, the service and every test that builds the service by hand.

    An unreadable table answers {} -- which is exactly the behaviour before
    this feature existed, so the matrix degrades to booked hours only rather
    than failing. The LCM reports the count alongside, so the degradation is
    visible on the page instead of looking like a quiet month.
    """
    from app.services import shift_log
    try:
        with shift_log.session() as pg:
            if pg is None:
                return {}
            return diverted_hours(pg, fd, td)
    except Exception:
        logger.warning("diverted hours unavailable for %s..%s", fd, td, exc_info=True)
        return {}


def declarations_detached(fd: date, td: date) -> list[dict[str, Any]]:
    """for_window() on its own session, never raising -- for the page's note."""
    from app.services import shift_log
    try:
        with shift_log.session() as pg:
            if pg is None:
                return []
            rows = for_window(pg, fd, td)
            for r in rows:
                r["from_date"] = r["from_date"].isoformat()
                r["to_date"] = r["to_date"].isoformat() if r["to_date"] else None
            return rows
    except Exception:
        logger.warning("diversion declarations unavailable", exc_info=True)
        return []


def machine_hours(db: Session, fd: date, td: date) -> dict[tuple[str, str, str], float]:
    """{(machine, loss head, material lost): hours} -- the same charge as
    diverted_hours(), split by machine for the per-equipment matrix.

    get_lcm_by_equipment checks that its rows foot to get_lcm's totals, so
    these two MUST be the same arithmetic. They are: one query, summed at two
    different grains.
    """
    out: dict[tuple[str, str, str], float] = {}
    try:
        for r in _charged(db, fd, td):
            if r["charged_hrs"] is None:
                continue
            key = (r["equipment_name"], r["reason_column"], r["nominal_material"])
            out[key] = out.get(key, 0.0) + float(r["charged_hrs"])
    except Exception:
        logger.warning("per-machine diverted hours unreadable", exc_info=True)
        return {}
    return {k: round(v, 2) for k, v in out.items()}


def machine_hours_detached(fd: date, td: date) -> dict[tuple[str, str, str], float]:
    """machine_hours() on a session of its own, and never raising."""
    from app.services import shift_log
    try:
        with shift_log.session() as pg:
            if pg is None:
                return {}
            return machine_hours(pg, fd, td)
    except Exception:
        logger.warning("per-machine diverted hours unavailable", exc_info=True)
        return {}
