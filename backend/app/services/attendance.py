"""Who actually came in, according to the face readers at the gate.

The mine already runs SmartFace: readers at the gates write to an MSSQL
database, and an HR application reads it. This platform reads the same punches
and nothing else — it never writes there, never corrects them, and never
becomes a second version of attendance. Where the two disagree, SmartFace is
right and this is stale.

WHY IT MATTERS HERE. Deployment readiness asks whether an operator is present,
and until now the only answer came from a supervisor ticking boxes on a screen
at half past five in the morning. A gate reader already knows. Taking presence
from the reader means the shift board starts the day half-filled and the
supervisor corrects the exceptions rather than entering the roll.

WHAT IT CANNOT SAY. A punch at the gate is not presence on a machine, and this
distinction is kept: the punch sets availability, which is one of the things
readiness reads, and nothing here decides that somebody operated anything.
Someone who punched in and went to the workshop is present and undeployed, and
that is the correct answer rather than a gap.

A punch is also not a decision. When the reader says nothing about a person —
no punch either way — that is recorded as nothing, not as absence. The mine has
gates people walk through without punching, and an operator marked absent by
silence is an operator who cannot be deployed for a reason nobody can see.
"""
from __future__ import annotations

import logging
import socket
from collections import OrderedDict
from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# The systems whose codes are the same numbers the readers know people by. The
# driver master's own codes are in there too — five digits that turned out to
# exist in SmartFace, which is what makes this join possible at all.
IDENTITY_SYSTEMS = ("SAP", "HRMS", "DRIVER_MASTER")

# Contract workmen are recorded under the contractor's own numbering, and the
# readers know them by exactly those numbers — the 211 CLL workmen are all
# enrolled in SmartFace under their 17xxx codes. This wider set is used by the
# attendance register; the shift board keeps the narrower one until the mine
# decides to widen it, because that would change what a live screen shows.
ALL_IDENTITY_SYSTEMS = IDENTITY_SYSTEMS + ("CONTRACTOR",)


def configured() -> bool:
    """Whether the mine has told this platform where the readers write."""
    return bool(settings.frs_host and settings.frs_user)


# How long to wait on the reader's host before giving up on it. Short, because
# this runs in front of a page somebody is waiting on.
_REACH_TIMEOUT = 3.0


def _connect():
    import pymssql                     # imported here so a missing driver is a
                                       # feature being off, not the app failing

    # BOUND THE WAIT BEFORE pymssql OPENS A SOCKET AT ALL.
    #
    # The two timeouts below look like they cover this and do not. `timeout`
    # bounds a query once connected; `login_timeout` bounds the login handshake
    # once TCP is up. NEITHER bounds the TCP connect itself, and that is the
    # one that hangs: a host that REFUSES the connection fails in milliseconds,
    # but a host that silently DROPS the SYN -- a firewall rule, a VPN down, a
    # machine that moved -- leaves the OS retrying on its own schedule, about
    # two minutes on Windows, with nothing in this file able to cut it short.
    #
    # The caller's try/except cannot fire until that finishes, so the request
    # is held for the whole two minutes and a worker with it. Found on 11 Dec
    # 2026: /api/ops/attendance/preview ran past 120s from a machine that
    # cannot route to the reader, while every timeout in sight read as covered.
    # A page that polls it would take the backend down one worker at a time.
    #
    # A plain socket with its own timeout settles it in three seconds and
    # raises the same way an unreachable reader already did, so every caller
    # keeps the handling it has.
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(_REACH_TIMEOUT)
    try:
        probe.connect((settings.frs_host, int(settings.frs_port)))
    except OSError as exc:
        raise ConnectionError(
            f"Attendance reader {settings.frs_host}:{settings.frs_port} "
            f"did not answer within {_REACH_TIMEOUT:g}s ({exc})") from exc
    finally:
        probe.close()

    return pymssql.connect(
        server=settings.frs_host, port=settings.frs_port,
        user=settings.frs_user, password=settings.frs_password,
        database=settings.frs_database, timeout=30, login_timeout=15,
    )


def punches_for(day: date | str, emp_nos: list[str]) -> dict[str, dict]:
    """First in and last out per person on a day, for the people asked about.

    One query for everybody rather than the stored procedure the HR application
    uses, which takes a single employee: a shift board asks about a hundred and
    thirty people at once, and a hundred and thirty round trips to another site
    is a screen nobody waits for.
    """
    if not configured() or not emp_nos:
        return {}

    on = day.isoformat() if isinstance(day, date) else str(day)[:10]
    wanted = sorted({e.strip() for e in emp_nos if e and e.strip()})
    if not wanted:
        return {}

    # BOUND PunchTime, AND FILTER ON THE ID RATHER THAN THE EMPLOYEE NUMBER.
    #
    # This read ONE day for thirty-two people in OVER TWO MINUTES, while
    # punch_days below reads a whole MONTH for the same roll in twelve seconds.
    # Two things were wrong, and the obvious one was not the one that mattered:
    #
    #   `e.EmpNo IN (...)` cannot be answered until the whole attendance table
    #   has been joined to the employee table, because the column being
    #   filtered lives on the far side of the join.
    #
    #   `a.AttendanceDate = ?` was the only bound on the attendance table, and
    #   it is not what the table is indexed on. EVERY other query in this file
    #   bounds `a.PunchTime` as well -- that is what `_punch_from`/`_punch_to`
    #   above are for, and this was the one query that did not use them.
    #
    # MEASURED, because the first guess was wrong: moving the filter to
    # `a.EmployeeID` on its own left it still over 120s. Adding the PunchTime
    # bound took it to 2.06s. The id filter is kept because it is correct and
    # free, but the PunchTime bound is what fixed it.
    #
    # `timeout=30` on the connection does not rescue any of this -- it never
    # fired. Found 11 Dec 2026; it is why /api/ops/attendance/preview hung.
    #
    # _employee_ids is the same cached lookup punch_days uses, so the mapping
    # costs nothing after the first call. The join stays, because EmpNo and
    # Name are still wanted on the way out.
    on_d = day if isinstance(day, date) else date.fromisoformat(on)

    try:
        with _connect() as conn:
            with conn.cursor(as_dict=True) as cur:
                ids = _employee_ids(cur)
                mine = [ids[e] for e in wanted if e in ids]
                if not mine:
                    return {}
                placeholders = ", ".join(["%d"] * len(mine))
                cur.execute(f"""
                    SELECT e.EmpNo,
                           e.Name,
                           MIN(CASE WHEN a.InOutMode = 1 THEN a.PunchTime END) AS first_in,
                           MAX(CASE WHEN a.InOutMode = 2 THEN a.PunchTime END) AS last_out,
                           COUNT(*)                                            AS punches
                    FROM Attendance.tblTAttendanceData a
                    JOIN dbo.tblMEmployee e ON e.ID = a.EmployeeID
                    WHERE a.EmployeeID IN ({placeholders})
                      AND a.PunchTime >= %s AND a.PunchTime < %s
                      AND a.AttendanceDate = %s
                    GROUP BY e.EmpNo, e.Name
                """, tuple(mine + [_punch_from(on_d), _punch_to(on_d), on]))
                rows = cur.fetchall()
    except Exception:                  # noqa: BLE001 — the board still works
        logger.warning("Attendance readers unreachable for %s", on, exc_info=True)
        raise

    return {
        r["EmpNo"]: {
            "emp_no": r["EmpNo"],
            "name": r["Name"],
            "first_in": r["first_in"],
            "last_out": r["last_out"],
            "punches": int(r["punches"] or 0),
        }
        for r in rows
    }


def register(db: Session, systems: tuple[str, ...] = ALL_IDENTITY_SYSTEMS) -> list[dict]:
    """Everyone on the register who can be matched to a reader, with the facts
    the attendance table shows beside their punches.

    Read from the platform in one query rather than joined per row: the
    register is the small side and the punches are the large one, so the shape
    of this decides whether the screen is one round trip or two hundred.
    """
    rows = db.execute(text("""
        SELECT DISTINCT ON (o.operator_id)
               o.operator_id, o.operator_ref, p.display_name,
               i.external_code AS emp_no,
               t.name AS trade, t.trade_group, t.operates_equipment,
               e.display_name AS employer, ou.name AS department,
               pl.name AS plant, o.designation
          FROM operator o
          JOIN party p            ON p.party_id = o.party_id
          JOIN party_identity i   ON i.party_id = o.party_id
          LEFT JOIN trade t       ON t.trade_id = o.trade_id
          LEFT JOIN party e       ON e.party_id = o.employer_party_id
          LEFT JOIN org_unit ou   ON ou.org_unit_id = o.org_unit_id
          LEFT JOIN plant pl      ON pl.plant_id = o.plant_id
         WHERE o.profile_status = 'ACTIVE'
           AND i.system = ANY(:systems) AND i.external_code IS NOT NULL
         ORDER BY o.operator_id, array_position(:systems, i.system)
    """), {"systems": list(systems)}).mappings().all()
    return [{**dict(r), "emp_no": (r["emp_no"] or "").strip()} for r in rows]


# EmpNo -> the reader database's own integer id, cached for the process.
#
# Filtering punches by EmpNo means LTRIM(RTRIM()) on a joined column, which
# stops SQL Server using its index on a 3.7-million-row table: one day took
# 7.5 seconds. Resolving the numbers to ids first and filtering on the indexed
# integer takes 1.7. The map is five thousand rows and half a second, and
# enrolment changes when somebody joins the mine.
_EMP_IDS: dict[str, int] = {}
_EMP_IDS_AT: float = 0.0
_EMP_TTL = 900.0


_DEVICES: dict[int, str] = {}
_DEVICES_AT: float = 0.0


def _device_names(cur) -> dict[int, str]:
    """Reader id to the name it was given when it was installed.

    Worth having because the names say where the gate is — the CLL workmen
    punch at SUKINDA MINES_CON_CLL_IN_1 and _OUT_1, which are the contractor's
    own gates. A few dozen rows, cached with the employee map.
    """
    global _DEVICES, _DEVICES_AT
    import time
    if _DEVICES and time.monotonic() - _DEVICES_AT < _EMP_TTL:
        return _DEVICES
    cur.execute("SELECT ID, LTRIM(RTRIM(Name)) AS name FROM dbo.tblMDevice")
    _DEVICES = {r["ID"]: r["name"] for r in cur.fetchall()}
    _DEVICES_AT = time.monotonic()
    return _DEVICES


def _employee_ids(cur) -> dict[str, int]:
    global _EMP_IDS, _EMP_IDS_AT
    import time
    if _EMP_IDS and time.monotonic() - _EMP_IDS_AT < _EMP_TTL:
        return _EMP_IDS
    cur.execute("SELECT ID, LTRIM(RTRIM(EmpNo)) AS emp_no FROM dbo.tblMEmployee")
    _EMP_IDS = {r["emp_no"]: r["ID"] for r in cur.fetchall() if r["emp_no"]}
    _EMP_IDS_AT = time.monotonic()
    return _EMP_IDS


# A month of punches, held briefly.
#
# The query is twenty-one seconds for a month. A month from last week cannot
# change; today's can, so three minutes — long enough that moving around the
# screen is free, short enough that a punch taken at the gate appears while the
# man is still walking to his machine.
#
# Bounded at eight, because a cache with no limit is a leak with good manners.
_DAYS_CACHE: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()
_DAYS_TTL = 180.0
_DAYS_MAX = 8


def _days_key(frm: str, to: str, emp_nos: list[str]) -> tuple:
    """What the answer depends on: the range, and exactly who was asked about.

    The employee set is part of the key, not decoration — a register narrowed
    to one contractor asks about fewer people and must not be handed the answer
    for everybody.
    """
    return (frm, to, hash(tuple(sorted(emp_nos))))


# How far a punch can sit from the day it is counted against.
#
# A night shift that starts on the 14th is punched out at 00:40 on the 15th,
# and SmartFace attributes it to the 14th — which is right, and is why the
# register must keep filtering on AttendanceDate. Measured across August and
# September for the mine's 204 people, PunchTime is either on the attendance
# date or exactly one day after it, never before.
#
# One day either side of that, because the cost is a few thousand extra rows
# scanned inside an index and the cost of being wrong is a missing shift.
_PUNCH_WINDOW_DAYS = 2


def _punch_from(d: date) -> str:
    """The earliest punch that could belong to day `d`."""
    return (d - timedelta(days=1)).isoformat()


def _punch_to(d: date) -> str:
    """One past the latest punch that could belong to day `d`."""
    return (d + timedelta(days=_PUNCH_WINDOW_DAYS)).isoformat()


def punch_days(day_from: date | str, day_to: date | str,
               emp_nos: list[str]) -> dict[tuple[str, str], dict]:
    """Every punch day in a range, keyed by (employee number, date).

    One query for the whole range and the whole roll. The alternative — a query
    per day — is thirty round trips to another site for a month's table, and
    the reader database is shared with the HR application people are using
    while this runs.

    First in and last out rather than every punch, because that is what a day
    row shows; the individual punches are a separate question and a separate
    query, asked only when somebody opens one person.
    """
    if not configured() or not emp_nos:
        return {}

    frm_d = day_from if isinstance(day_from, date) else date.fromisoformat(str(day_from)[:10])
    to_d = day_to if isinstance(day_to, date) else date.fromisoformat(str(day_to)[:10])
    frm, to = frm_d.isoformat(), to_d.isoformat()
    wanted = sorted({e.strip() for e in emp_nos if e and e.strip()})
    if not wanted:
        return {}

    # THE COPY FIRST (migration 215, app/services/punch_sync.py). Indexed
    # here, so a month for the whole roll is milliseconds instead of the 10-25 s
    # the readers take to hand back the same rows. None means the copy does not
    # cover this question yet -- a range before COPY_FROM, or somebody added
    # to the register since the last pass -- and it is asked live, as before.
    copied = _days_from_copy(frm_d, to_d, wanted)
    if copied is not None:
        return copied

    import time as _time
    key = _days_key(frm, to, wanted)
    hit = _DAYS_CACHE.get(key)
    if hit and _time.monotonic() - hit[0] < _DAYS_TTL:
        _DAYS_CACHE.move_to_end(key)
        return hit[1]

    try:
        with _connect() as conn:
            with conn.cursor(as_dict=True) as cur:
                ids = _employee_ids(cur)
                mine = {ids[e]: e for e in wanted if e in ids}
                if not mine:
                    return {}
                placeholders = ", ".join(["%d"] * len(mine))
                # PunchTime is in the index; AttendanceDate is not, and is the
                # only thing the old query filtered on — which is why a month
                # never finished. PunchTime narrows the search, AttendanceDate
                # still decides the day. See the note on _PUNCH_WINDOW_DAYS.
                cur.execute(f"""
                    SELECT a.EmployeeID                                     AS emp_id,
                           a.AttendanceDate                                 AS on_date,
                           MIN(CASE WHEN a.InOutMode = 1 THEN a.PunchTime END) AS first_in,
                           MAX(CASE WHEN a.InOutMode = 2 THEN a.PunchTime END) AS last_out,
                           COUNT(*)                                         AS punches,
                           COUNT(DISTINCT a.DeviceID)                       AS devices,
                           -- The gate they used, not strictly the gate of the
                           -- first punch: readers are installed as IN gates or
                           -- OUT gates, so a worker uses one of each and the
                           -- lowest id is that one. Keeping it inside the same
                           -- aggregate costs nothing; a window function to be
                           -- exactly right would cost a scan.
                           MIN(CASE WHEN a.InOutMode = 1 THEN a.DeviceID END) AS in_device,
                           MIN(CASE WHEN a.InOutMode = 2 THEN a.DeviceID END) AS out_device
                      FROM Attendance.tblTAttendanceData a
                     WHERE a.EmployeeID IN ({placeholders})
                       AND a.PunchTime >= %s AND a.PunchTime < %s
                       AND a.AttendanceDate BETWEEN %s AND %s
                     GROUP BY a.EmployeeID, a.AttendanceDate
                """, tuple(list(mine) + [_punch_from(frm_d), _punch_to(to_d), frm, to]))
                rows = cur.fetchall()
                devices = _device_names(cur)
    except Exception:                  # noqa: BLE001 — the register still works
        logger.warning("Attendance readers unreachable for %s..%s", frm, to, exc_info=True)
        raise

    answer = {
        (mine[r["emp_id"]], r["on_date"].isoformat()): {
            "first_in": r["first_in"],
            "last_out": r["last_out"],
            "punches": int(r["punches"] or 0),
            "devices": int(r["devices"] or 0),
            "in_gate": devices.get(r["in_device"]),
            "out_gate": devices.get(r["out_device"]),
        }
        for r in rows if r["emp_id"] in mine
    }
    _DAYS_CACHE[key] = (_time.monotonic(), answer)
    _DAYS_CACHE.move_to_end(key)
    while len(_DAYS_CACHE) > _DAYS_MAX:
        _DAYS_CACHE.popitem(last=False)
    return answer


def punches_on(day: date | str, emp_no: str) -> list[dict]:
    """Every punch one person made on one day, in order, with the reader that
    took it. This is what a day row expands into."""
    if not configured() or not emp_no:
        return []
    on = day.isoformat() if isinstance(day, date) else str(day)[:10]
    # Resolved to the reader's own integer id first, and bounded on PunchTime,
    # for the same reason as punch_days: LTRIM(RTRIM(EmpNo)) on a joined column
    # cannot use the index, and AttendanceDate is not in one at all. One row
    # expanded is not a month, but it is one query per click.
    sql = """
        SELECT a.PunchTime, a.InOutMode, a.DeviceID,
               d.Name AS device_name
        FROM Attendance.tblTAttendanceData a
        LEFT JOIN dbo.tblMDevice d ON d.ID = a.DeviceID
        WHERE a.EmployeeID = %d
          AND a.PunchTime >= %s AND a.PunchTime < %s
          AND a.AttendanceDate = %s
        ORDER BY a.PunchTime
    """
    on_d = day if isinstance(day, date) else date.fromisoformat(on)
    copied = _punches_from_copy(on_d, emp_no.strip())
    if copied is not None:
        return copied
    with _connect() as conn:
        with conn.cursor(as_dict=True) as cur:
            emp_id = _employee_ids(cur).get(emp_no.strip())
            if emp_id is None:
                return []
            cur.execute(sql, (emp_id, _punch_from(on_d), _punch_to(on_d), on))
            return [{
                "at": r["PunchTime"],
                "direction": "IN" if r["InOutMode"] == 1 else "OUT",
                "device": (r["device_name"] or f"reader {r['DeviceID']}").strip(),
            } for r in cur.fetchall()]


def operator_codes(db: Session) -> dict[int, str]:
    """Operator → the employee number the readers know them by.

    The first identity found among the systems that use that numbering. An
    operator with none is simply not in the answer: they cannot be matched, and
    guessing by name is how two people called Sahoo become one.
    """
    rows = db.execute(text("""
        SELECT DISTINCT ON (o.operator_id) o.operator_id, i.external_code
        FROM operator o
        JOIN party_identity i ON i.party_id = o.party_id
        WHERE o.profile_status = 'ACTIVE'
          AND i.system = ANY(:systems) AND i.external_code IS NOT NULL
        ORDER BY o.operator_id,
                 array_position(:systems, i.system)
    """), {"systems": list(IDENTITY_SYSTEMS)}).mappings().all()
    return {r["operator_id"]: r["external_code"].strip() for r in rows}


# ═══════════════════════════════════════════════════════════════════════════
# Reading the copy (migration 215)
# ═══════════════════════════════════════════════════════════════════════════

def copy_status() -> dict | None:
    """When the copy last caught up with the readers, for the screen to say."""
    from app import minehub_db
    if minehub_db.SessionLocal is None:
        return None
    try:
        with minehub_db.SessionLocal() as pg:
            r = pg.execute(text("""
                SELECT last_ok_at, last_error, last_run_at
                  FROM frs_punch_sync WHERE sync_id = 1
            """)).mappings().first()
            return dict(r) if r else None
    except Exception:                                    # noqa: BLE001
        return None


def _copy_covers(pg, frm: date, emp_nos: list[str]) -> bool:
    """True when every person asked about has been copied from before `frm`.

    People the readers do not know at all (frs_punch_sync.unmatched) count as
    covered: there is nothing of theirs to copy, live or otherwise.
    """
    from app.services.punch_sync import COPY_FROM
    if frm < COPY_FROM:
        return False
    st = pg.execute(text(
        "SELECT last_ok_at, unmatched FROM frs_punch_sync WHERE sync_id = 1")).first()
    if not st or st[0] is None:
        return False
    unmatched = set(st[1] or [])
    have = {r[0] for r in pg.execute(text(
        "SELECT emp_no FROM frs_punch_coverage WHERE emp_no = ANY(:n) AND covered_from <= :f"),
        {"n": emp_nos, "f": frm}).all()}
    return all(e in have or e in unmatched for e in emp_nos)


def _days_from_copy(frm: date, to: date, emp_nos: list[str]) -> dict | None:
    from app import minehub_db
    if minehub_db.SessionLocal is None or not emp_nos:
        return None
    try:
        with minehub_db.SessionLocal() as pg:
            if not _copy_covers(pg, frm, emp_nos):
                return None
            rows = pg.execute(text("""
                SELECT p.emp_no, p.attendance_date AS on_date,
                       MIN(p.punch_time) FILTER (WHERE p.in_out = 1) AS first_in,
                       MAX(p.punch_time) FILTER (WHERE p.in_out = 2) AS last_out,
                       COUNT(*)                                      AS punches,
                       COUNT(DISTINCT p.device_id)                   AS devices,
                       MIN(p.device_id) FILTER (WHERE p.in_out = 1)  AS in_device,
                       MIN(p.device_id) FILTER (WHERE p.in_out = 2)  AS out_device
                  FROM frs_punch p
                 WHERE p.emp_no = ANY(:n)
                   AND p.attendance_date BETWEEN :f AND :t
                 GROUP BY p.emp_no, p.attendance_date
            """), {"n": emp_nos, "f": frm, "t": to}).mappings().all()
            names = dict(pg.execute(text("SELECT device_id, name FROM frs_device")).all())
    except Exception:                                    # noqa: BLE001
        logger.warning("punch copy unreadable; asking the readers", exc_info=True)
        return None
    return {
        (r["emp_no"], r["on_date"].isoformat()): {
            "first_in": r["first_in"],
            "last_out": r["last_out"],
            "punches": int(r["punches"] or 0),
            "devices": int(r["devices"] or 0),
            "in_gate": names.get(r["in_device"]),
            "out_gate": names.get(r["out_device"]),
        }
        for r in rows
    }


def _punches_from_copy(on: date, emp_no: str) -> list[dict] | None:
    from app import minehub_db
    if minehub_db.SessionLocal is None or not emp_no:
        return None
    try:
        with minehub_db.SessionLocal() as pg:
            if not _copy_covers(pg, on, [emp_no]):
                return None
            rows = pg.execute(text("""
                SELECT p.punch_time, p.in_out, p.device_id, d.name
                  FROM frs_punch p
                  LEFT JOIN frs_device d ON d.device_id = p.device_id
                 WHERE p.emp_no = :n AND p.attendance_date = :d
                 ORDER BY p.punch_time
            """), {"n": emp_no, "d": on}).all()
    except Exception:                                    # noqa: BLE001
        logger.warning("punch copy unreadable; asking the readers", exc_info=True)
        return None
    return [{
        "at": t,
        "direction": "IN" if m == 1 else "OUT",
        "device": (name or f"reader {dev}").strip(),
    } for t, m, dev, name in rows]
