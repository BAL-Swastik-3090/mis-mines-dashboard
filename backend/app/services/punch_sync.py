"""Copy the face readers' punches into minehub, so the screens read them fast.

WHY A COPY. The readers' SQL Server has one index on its punch table --
(EmployeeID, DeviceID, PunchTime, InOutMode) -- and AttendanceDate, the day a
punch counts against, is not in it. Measured 16 Dec 2026 for the mine's 236
people and a fortnight: counting the punches 0.2 s (the index answers it
alone), reading them 17 s (each row fetched from disk separately, ~3 ms). The
Activity tab paid that on every load and gave up when the HR application was
busy. Migration 215 holds the copy; app/services/attendance.py reads it.

HOW IT STAYS RIGHT.

  Every pass (two minutes): for everybody already copied, compare KEYS over
  the last three days -- the index-only read, a fraction of a second -- and
  fetch whole rows only for keys that are new. Keys that have gone at the
  reader are removed here.

  Once a night: the same comparison over the last forty days, which is how a
  punch corrected or removed at the reader days later is corrected here.

  Somebody new on the register: their history from COPY_FROM is copied in
  five-day pieces, and only then are they marked covered. Until then the
  screens read them live, as before.

The readers' database is only ever read.

Runs inside the API, which has two workers; a Postgres advisory lock means
only one of them copies at a time and the other simply skips its turn.
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta

from sqlalchemy import text

from app import minehub_db
from app.services import attendance as frs

logger = logging.getLogger(__name__)

# The earliest day copied. Ranges that start before it are read live, so
# nothing older stops working; it is just not fast.
COPY_FROM = date(2026, 7, 1)

SYNC_SECONDS = 120          # a punch shows on the screen within about this
RECENT_DAYS = 3             # every pass re-compares this many days back
DEEP_DAYS = 40              # the nightly re-check
DEEP_AFTER_HOUR = 2         # ...run after 02:00, when nobody is at the screen
BACKFILL_DAYS = 5           # one backfill query: ~2,000 rows, well inside 30 s
KEY_BATCH = 150             # new rows fetched by key, this many per query

_LOCK_KEY = 815_215         # pg advisory lock id; any constant unique to this job


def _ids_sql(n: int) -> str:
    return ", ".join(["%d"] * n)


def _upstream_keys(cur, ids: list[int], frm: datetime, to: datetime) -> set[tuple]:
    """Every punch key in the window. Index-only, so it is cheap."""
    if not ids:
        return set()
    cur.execute(f"""
        SELECT EmployeeID, DeviceID, PunchTime, InOutMode
          FROM Attendance.tblTAttendanceData
         WHERE EmployeeID IN ({_ids_sql(len(ids))})
           AND PunchTime >= %s AND PunchTime < %s
    """, tuple(ids) + (frm, to))
    return {(int(r["EmployeeID"]), int(r["DeviceID"]), r["PunchTime"], int(r["InOutMode"]))
            for r in cur.fetchall()}


def _local_keys(pg, ids: list[int], frm: datetime, to: datetime) -> set[tuple]:
    if not ids:
        return set()
    rows = pg.execute(text("""
        SELECT emp_id, device_id, punch_time, in_out
          FROM frs_punch
         WHERE emp_id = ANY(:ids) AND punch_time >= :f AND punch_time < :t
    """), {"ids": ids, "f": frm, "t": to}).all()
    return {(int(a), int(b), c, int(d)) for a, b, c, d in rows}


def _fetch_by_keys(cur, keys: list[tuple]) -> list[dict]:
    """Whole rows for these keys. Each is an index seek plus one row read."""
    out: list[dict] = []
    for i in range(0, len(keys), KEY_BATCH):
        part = keys[i:i + KEY_BATCH]
        cond = " OR ".join(
            ["(EmployeeID = %d AND DeviceID = %d AND PunchTime = %s AND InOutMode = %d)"]
            * len(part))
        args: list = []
        for k in part:
            args.extend(k)
        cur.execute(f"""
            SELECT EmployeeID, DeviceID, PunchTime, InOutMode, AttendanceDate
              FROM Attendance.tblTAttendanceData
             WHERE {cond}
        """, tuple(args))
        out.extend(cur.fetchall())
    return out


def _fetch_range(cur, ids: list[int], frm: datetime, to: datetime) -> list[dict]:
    """Whole rows for a window -- the backfill read."""
    cur.execute(f"""
        SELECT EmployeeID, DeviceID, PunchTime, InOutMode, AttendanceDate
          FROM Attendance.tblTAttendanceData
         WHERE EmployeeID IN ({_ids_sql(len(ids))})
           AND PunchTime >= %s AND PunchTime < %s
    """, tuple(ids) + (frm, to))
    return cur.fetchall()


def _insert(pg, rows: list[dict], emp_no_of: dict[int, str]) -> int:
    payload = [{
        "e": int(r["EmployeeID"]), "d": int(r["DeviceID"]), "p": r["PunchTime"],
        "m": int(r["InOutMode"]), "n": emp_no_of.get(int(r["EmployeeID"]), ""),
        "a": r["AttendanceDate"],
    } for r in rows if r.get("AttendanceDate") is not None]
    if not payload:
        return 0
    pg.execute(text("""
        INSERT INTO frs_punch (emp_id, device_id, punch_time, in_out, emp_no, attendance_date)
        VALUES (:e, :d, :p, :m, :n, :a)
        ON CONFLICT (emp_id, device_id, punch_time, in_out)
        DO UPDATE SET attendance_date = EXCLUDED.attendance_date,
                      emp_no = EXCLUDED.emp_no
         WHERE frs_punch.attendance_date IS DISTINCT FROM EXCLUDED.attendance_date
            OR frs_punch.emp_no IS DISTINCT FROM EXCLUDED.emp_no
    """), payload)
    return len(payload)


def _delete(pg, keys: list[tuple]) -> int:
    if not keys:
        return 0
    pg.execute(text("""
        DELETE FROM frs_punch
         WHERE emp_id = :e AND device_id = :d AND punch_time = :p AND in_out = :m
    """), [{"e": k[0], "d": k[1], "p": k[2], "m": k[3]} for k in keys])
    return len(keys)


def _reconcile(cur, pg, ids: list[int], frm: datetime, to: datetime,
               emp_no_of: dict[int, str]) -> tuple[int, int]:
    """Make the copy match the readers over one window, for these people."""
    up = _upstream_keys(cur, ids, frm, to)
    here = _local_keys(pg, ids, frm, to)
    new = sorted(up - here)
    gone = sorted(here - up)
    added = _insert(pg, _fetch_by_keys(cur, new), emp_no_of) if new else 0
    removed = _delete(pg, gone)
    pg.commit()
    return added, removed


def run_once(force_deep: bool = False) -> dict:
    """One pass. Returns what it did; never raises for an unreachable reader."""
    if minehub_db.engine is None or not frs.configured():
        return {"skipped": "not configured"}

    # A session-level lock on a connection of its own, committed at once so
    # the connection sits idle (not idle-in-transaction) while the copy runs.
    lock = minehub_db.engine.connect()
    try:
        got = lock.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _LOCK_KEY}).scalar()
        lock.commit()
        if not got:
            return {"skipped": "another worker is copying"}
        try:
            return _run_locked(force_deep)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _LOCK_KEY})
            lock.commit()
    finally:
        lock.close()


def _run_locked(force_deep: bool) -> dict:
    started = time.monotonic()
    added = removed = backfilled = 0
    deep = False
    with minehub_db.SessionLocal() as pg:
        pg.execute(text("UPDATE frs_punch_sync SET last_run_at = now() WHERE sync_id = 1"))
        pg.commit()
        try:
            people = frs.register(pg)
            wanted = sorted({p["emp_no"] for p in people if p["emp_no"]})
            now = datetime.now()
            tomorrow = datetime.combine(now.date() + timedelta(days=2), datetime.min.time())

            with frs._connect() as conn:
                with conn.cursor(as_dict=True) as cur:
                    ids_by_no = frs._employee_ids(cur)
                    devices = frs._device_names(cur)

                    # The gates' names, kept for the expanded punch list.
                    if devices:
                        pg.execute(text("""
                            INSERT INTO frs_device (device_id, name) VALUES (:i, :n)
                            ON CONFLICT (device_id) DO UPDATE
                               SET name = EXCLUDED.name, updated_at = now()
                             WHERE frs_device.name IS DISTINCT FROM EXCLUDED.name
                        """), [{"i": int(k), "n": v or f"reader {k}"} for k, v in devices.items()])

                    matched = {ids_by_no[e]: e for e in wanted if e in ids_by_no}
                    unmatched = [e for e in wanted if e not in ids_by_no]
                    emp_no_of = dict(matched)

                    covered = {int(r[0]) for r in pg.execute(text(
                        "SELECT emp_id FROM frs_punch_coverage WHERE emp_id = ANY(:i)"),
                        {"i": list(matched)}).all()}
                    old = sorted(i for i in matched if i in covered)
                    newcomers = sorted(i for i in matched if i not in covered)

                    # 1. The recent window, for everybody already copied.
                    if old:
                        a, r = _reconcile(cur, pg, old,
                                          datetime.combine(now.date() - timedelta(days=RECENT_DAYS),
                                                           datetime.min.time()),
                                          tomorrow, emp_no_of)
                        added += a; removed += r

                    # 2. The nightly forty-day re-check.
                    last_deep = pg.execute(text(
                        "SELECT last_deep_at FROM frs_punch_sync WHERE sync_id = 1")).scalar()
                    if old and (force_deep or (
                            now.hour >= DEEP_AFTER_HOUR
                            and (last_deep is None or last_deep.date() < now.date()))):
                        a, r = _reconcile(cur, pg, old,
                                          datetime.combine(now.date() - timedelta(days=DEEP_DAYS),
                                                           datetime.min.time()),
                                          tomorrow, emp_no_of)
                        added += a; removed += r
                        pg.execute(text("UPDATE frs_punch_sync SET last_deep_at = now() WHERE sync_id = 1"))
                        pg.commit()
                        deep = True

                    # 3. Newcomers: their history, in pieces, then covered.
                    #    One day before COPY_FROM, because a night shift's
                    #    punch can count against the day before it was taken.
                    if newcomers:
                        start = COPY_FROM - timedelta(days=1)
                        day = start
                        while day < tomorrow.date():
                            nxt = min(day + timedelta(days=BACKFILL_DAYS), tomorrow.date())
                            rows = _fetch_range(cur, newcomers,
                                                datetime.combine(day, datetime.min.time()),
                                                datetime.combine(nxt, datetime.min.time()))
                            backfilled += _insert(pg, rows, emp_no_of)
                            pg.commit()
                            day = nxt
                        pg.execute(text("""
                            INSERT INTO frs_punch_coverage (emp_id, emp_no, covered_from)
                            VALUES (:i, :n, :f)
                            ON CONFLICT (emp_id) DO UPDATE
                               SET emp_no = EXCLUDED.emp_no, covered_from = EXCLUDED.covered_from,
                                   covered_at = now()
                        """), [{"i": i, "n": emp_no_of[i], "f": COPY_FROM} for i in newcomers])

            took = round(time.monotonic() - started, 2)
            pg.execute(text("""
                UPDATE frs_punch_sync
                   SET last_ok_at = now(), last_added = :a, last_removed = :r,
                       last_seconds = :s, last_error = NULL, unmatched = :u
                 WHERE sync_id = 1
            """), {"a": added + backfilled, "r": removed, "s": took, "u": unmatched})
            pg.commit()
            return {"added": added, "removed": removed, "backfilled": backfilled,
                    "newcomers": len(newcomers), "deep": deep, "seconds": took}
        except Exception as exc:                        # noqa: BLE001
            pg.rollback()
            pg.execute(text("""
                UPDATE frs_punch_sync SET last_error = :e, last_seconds = :s WHERE sync_id = 1
            """), {"e": f"{type(exc).__name__}: {exc}"[:500],
                   "s": round(time.monotonic() - started, 2)})
            pg.commit()
            logger.warning("punch copy failed", exc_info=True)
            return {"error": str(exc)[:200]}
