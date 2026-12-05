"""The three live-Postgres checks owed for the session-security change.

    cd D:\\Mines_Dashboard\\backend
    venv\\Scripts\\python.exe ..\\verify_session_security.py

Written 2026-11-01, when the 20-minute idle timeout and one-session-per-user
change were made. Postgres was unreachable from the dev machine that day
(no pg_hba.conf entry), so these three were confirmed only as rendered SQL
TEXT and never executed. Everything else was unit-tested and passed.

Read-only except for check 1, which inserts one throwaway row under a
reserved employee id and deletes it again in the same transaction.

The one that matters is check 1. 'SUPERSEDED' is 10 characters; nothing longer
than 'LOGOUT' (6) was ever written to end_reason before. If the column is
narrower, supersede_other_sessions() throws — and because it is deliberately
best-effort, login still succeeds and the user simply keeps two sessions. The
feature fails silently, which is the worst way for a security control to fail.
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "backend"))

from sqlalchemy import text                                    # noqa: E402
from app.services.auth import (                                # noqa: E402
    _auth_db, SESS_TBL, IDLE_MINUTES, APP_SOURCE,
)

ok = bad = 0


def check(label, cond, detail=""):
    global ok, bad
    if cond:
        ok += 1
        print(f"  PASS  {label} {detail}")
    else:
        bad += 1
        print(f"  FAIL  {label} {detail}")


print(f"policy in code: IDLE_MINUTES = {IDLE_MINUTES}\n")

with _auth_db() as s:
    # ── 1. can end_reason actually hold 'SUPERSEDED'? ────────────────────
    print("=== 1. end_reason column width (the silent-failure one) ===")
    col = s.execute(text("""
        SELECT data_type, character_maximum_length
          FROM information_schema.columns
         WHERE table_name = :t AND column_name = 'end_reason'"""),
        {"t": SESS_TBL.split(".")[-1]}).first()
    if not col:
        check("end_reason column exists", False, "-> column not found")
    else:
        dtype, width = col
        print(f"  end_reason is {dtype}"
              + (f"({width})" if width else " (unbounded)"))
        check("wide enough for 'SUPERSEDED' (10 chars)",
              width is None or width >= 10,
              f"-> limit {width}" if width else "-> no limit")

        # Prove it rather than infer it: write the real value, then roll back.
        try:
            s.execute(text(
                f"""INSERT INTO {SESS_TBL}
                      (session_id, emp_id, app_source, login_at, last_active_at,
                       is_active, end_reason)
                    VALUES ('__verify__', '__verify__', :app, NOW(), NOW(),
                            FALSE, 'SUPERSEDED')"""), {"app": APP_SOURCE})
            back = s.execute(text(
                f"SELECT end_reason FROM {SESS_TBL} "
                f"WHERE session_id = '__verify__'")).scalar()
            check("a real 'SUPERSEDED' row stores and reads back intact",
                  back == "SUPERSEDED", f"-> stored as {back!r}")
        except Exception as exc:                                # noqa: BLE001
            check("a real 'SUPERSEDED' row stores and reads back intact",
                  False, f"-> {str(exc)[:120]}")
        finally:
            s.rollback()        # nothing from this check is kept

    # ── 2. the idle interval get_session runs on every request ──────────
    print("\n=== 2. the idle INTERVAL clause executes ===")
    try:
        now, cutoff = s.execute(text(
            f"SELECT NOW(), NOW() - INTERVAL '{IDLE_MINUTES} minutes'")).first()
        mins = round((now - cutoff).total_seconds() / 60)
        check("clause parses and the window is the policy", mins == IDLE_MINUTES,
              f"-> {mins} min")
        live = s.execute(text(
            f"""SELECT count(*) FROM {SESS_TBL}
                 WHERE is_active AND app_source = :app
                   AND last_active_at > (NOW() - INTERVAL '{IDLE_MINUTES} minutes')"""),
            {"app": APP_SOURCE}).scalar()
        print(f"  (sessions currently inside the {IDLE_MINUTES}-min window: {live})")
    except Exception as exc:                                    # noqa: BLE001
        check("clause parses", False, f"-> {str(exc)[:120]}")

    # ── 3. end_idle_sessions' make_interval ─────────────────────────────
    print("\n=== 3. end_idle_sessions' make_interval executes ===")
    try:
        n = s.execute(text(
            f"""SELECT count(*) FROM {SESS_TBL}
                 WHERE is_active AND app_source = :app
                   AND last_active_at < (now() - make_interval(mins => :idle))"""),
            {"app": APP_SOURCE, "idle": IDLE_MINUTES}).scalar()
        check("make_interval(mins => :idle) parses and binds", True,
              f"-> {n} session(s) the sweeper would close now")
    except Exception as exc:                                    # noqa: BLE001
        check("make_interval(mins => :idle) parses and binds", False,
              f"-> {str(exc)[:120]}")

    # ── and the thing the change was for ────────────────────────────────
    print("\n=== effect: is anyone still signed in twice? ===")
    dupes = s.execute(text(
        f"""SELECT emp_id, count(*) FROM {SESS_TBL}
             WHERE is_active AND app_source = :app
             GROUP BY emp_id HAVING count(*) > 1 ORDER BY 2 DESC"""),
        {"app": APP_SOURCE}).all()
    for emp, n in dupes:
        print(f"    {emp:12} {n} open")
    check("no employee has more than one open session", not dupes,
          f"-> {len(dupes)} with duplicates"
          if dupes else "(was: 1 employee with 3, before the change)")

    sup = s.execute(text(
        f"""SELECT count(*) FROM {SESS_TBL}
             WHERE app_source = :app AND end_reason = 'SUPERSEDED'"""),
        {"app": APP_SOURCE}).scalar()
    print(f"  sessions closed as SUPERSEDED so far: {sup}")

print(f"\n{ok} passed, {bad} failed")
if bad:
    print("\nIf check 1 failed, widen the column — DDL runs direct on prod:")
    print(f"    ALTER TABLE {SESS_TBL} ALTER COLUMN end_reason TYPE varchar(20);")
sys.exit(1 if bad else 0)
