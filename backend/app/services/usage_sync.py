"""Keep the usage mirror current from our own session tables.

WHAT THE MIRROR IS. `usage_session` and `usage_page_view` in minehub are what
the Usage screen reads. They are indexed on (app_source, date), which is why
they exist: the screen's questions are all "ours, over a period", and no
source table is laid out for that.

WHERE THE ROWS COME FROM. `mines_user_session` and `mines_page_view`, in this
same database, written by services/auth.py on every sign-in and every page
opened. Both tables hold nothing but MINES, so there is nothing to filter.

── THIS NO LONGER READS MySQL ───────────────────────────────────────────────
It used to also copy `digital_apps_user_sessions` and
`digital_apps_page_views` from the shared balcorpdb on MySQL -- the company
log that twenty-five applications write to. Neither has an index led by
app_source, so finding our rows meant reading everybody's, and the index that
would fix it was not ours to add. That is what the mirror was built for.

Those two reads were removed on 28 November 2026, for a reason the data had
already settled: **the shared log stopped carrying us.** Sign-in moved to
Postgres, and the last MINES row written to MySQL was 23 November. The screen
stayed current only because these two local sources had been added alongside.
Every MINES row the shared log ever held -- 1,563 sessions and 5,389 page
views -- was confirmed present in the mirror before the reads were cut, so
nothing was left behind; that history stays in the mirror and is still shown.

The shared tables are untouched and unread. They are the company's log, not
ours, and other applications still write them. Also note that Postgres now
carries its own copies of them, in the `balcorpdb`, `finance` and `scm`
schemas -- this module deliberately reads none of those either. Our sessions
are written here, so here is where they are read from.

── WHY IT IS NOT A WATERMARK ON login_at ────────────────────────────────────
A session row keeps changing after it is written. `last_active_at` moves while
somebody works, `logout_at`, `duration_minutes` and `end_reason` arrive when
they leave, and `is_active` flips. "Everything newer than last time" would
copy each session once, in its opening state, and never notice it ended --
every session in the mirror would read as still open.

So the question asked is "everything that CHANGED since last time", on
`last_active_at`, and the watermark is rewound by a margin before each pass.
The margin covers a row written while the previous pass was mid-flight, which
would otherwise fall in the gap between two runs and never be seen again.

Page views are nearly append-only, but `time_spent_seconds` is written when
the reader leaves the page rather than when they arrive, so those are re-read
over a window too.

A COPY, NEVER THE RECORD. mines_user_session and mines_page_view stay the
place a session is written. The mirror can be dropped and rebuilt from them at
any time, and on an empty database that is exactly what the first pass does --
except for the MySQL-era history, which exists only here now.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# How often a pass runs. The screen holds its assembled answer for sixty
# seconds anyway, so a shorter cycle would buy nothing a reader could see.
SYNC_SECONDS = 45

# How far back each pass re-reads. Covers a row written while the previous
# pass was mid-flight. Both tables are now in one database so there is no
# longer a clock difference between two servers to absorb, but the margin is
# kept: it is what makes the stale-session sweep below safe to scope.
OVERLAP = timedelta(minutes=30)

#: The sources this module actually syncs, in the order a pass runs them.
#:
#: usage_sync_state still carries two rows for the retired MySQL sources,
#: frozen at the last pass that read them. They are left alone -- deleting
#: them would throw away the record of when the cut happened -- but freshness()
#: must not see them, or the screen would report the mirror as permanently
#: days old on the strength of a source nothing reads.
SOURCES = ("mines_user_session", "mines_page_view")


def _since(pg: Session, source_table: str, full: bool) -> datetime:
    """Where this pass starts reading.

    `full` forces the beginning of time, which is what an empty mirror needs
    and what a rebuild asks for.
    """
    if full:
        return datetime(2000, 1, 1)
    row = pg.execute(text(
        "SELECT watermark FROM usage_sync_state WHERE source_table = :t"),
        {"t": source_table}).first()
    if not row or not row[0]:
        return datetime(2000, 1, 1)
    return row[0] - OVERLAP


def _mark(pg: Session, source_table: str, watermark: datetime | None,
          rows: int, error: str | None) -> None:
    pg.execute(text("""
        INSERT INTO usage_sync_state (source_table, watermark, last_run_at,
                                      last_rows, last_error)
        VALUES (:t, :w, now(), :n, :e)
        ON CONFLICT (source_table) DO UPDATE
           SET watermark   = COALESCE(EXCLUDED.watermark, usage_sync_state.watermark),
               last_run_at = EXCLUDED.last_run_at,
               last_rows   = EXCLUDED.last_rows,
               last_error  = EXCLUDED.last_error
    """), {"t": source_table, "w": watermark, "n": rows, "e": error})


def _sync_sessions(pg: Session, full: bool) -> int:
    """Both tables are in THIS database, so the copy is one INSERT ... SELECT
    with no round trip through Python."""
    since = _since(pg, "mines_user_session", full)
    res = pg.execute(text("""
        INSERT INTO usage_session (
            session_id, app_source, emp_id, emp_name, role, department,
            login_at, last_active_at, logout_at, duration_minutes,
            is_active, end_reason, ip_address, device_type, browser, os,
            synced_at)
        SELECT session_id, app_source, emp_id, emp_name, role, department,
               login_at, last_active_at, logout_at, duration_minutes,
               is_active, end_reason, ip_address, device_type, browser, os,
               now()
          FROM mines_user_session
         WHERE last_active_at >= :since
        ON CONFLICT (session_id) DO UPDATE SET
            emp_name = EXCLUDED.emp_name, role = EXCLUDED.role,
            department = EXCLUDED.department,
            last_active_at = EXCLUDED.last_active_at,
            logout_at = EXCLUDED.logout_at,
            duration_minutes = EXCLUDED.duration_minutes,
            is_active = EXCLUDED.is_active,
            end_reason = EXCLUDED.end_reason,
            ip_address = EXCLUDED.ip_address,
            device_type = EXCLUDED.device_type,
            browser = EXCLUDED.browser, os = EXCLUDED.os,
            synced_at = now()
    """), {"since": since})
    high = pg.execute(text(
        "SELECT MAX(last_active_at) FROM mines_user_session "
        "WHERE last_active_at >= :since"), {"since": since}).scalar()
    n = res.rowcount or 0

    # ── A SESSION THAT ENDED OUTSIDE THE WINDOW ─────────────────────────────
    # Signing out sets is_active, logout_at and end_reason, and deliberately
    # does NOT touch last_active_at -- 468 rows today have logout_at later
    # than last_active_at. So a session that is signed out more than OVERLAP
    # after its last page falls outside the re-read above and would stay
    # is_active in the mirror for good. A mirror that reports somebody as
    # still signed in three days later is worse than one a minute behind.
    #
    # The previous version of this sweep asked MySQL whether the session was
    # still live, which could only ever answer for a session MySQL knew
    # about. It asks the table the session is actually written in now.
    pg.execute(text("""
        UPDATE usage_session u
           SET is_active = false,
               logout_at = COALESCE(s.logout_at, u.logout_at),
               end_reason = COALESCE(s.end_reason, u.end_reason),
               duration_minutes = COALESCE(s.duration_minutes, u.duration_minutes),
               synced_at = now()
          FROM mines_user_session s
         WHERE s.session_id = u.session_id
           AND u.is_active AND NOT s.is_active
           AND u.last_active_at < :cut
    """), {"cut": datetime.now() - OVERLAP})

    _mark(pg, "mines_user_session", high, n, None)
    return n


def _sync_page_views(pg: Session, full: bool) -> int:
    """Copied under a NEGATED id, which is not a trick but a necessity.

    usage_page_view keys on page_view_id, and it already holds MySQL's row
    ids -- 4,262,923 to 5,225,029 today. mines_page_view has its own sequence
    starting at 1. The two do not collide yet; they collide the day
    mines_page_view reaches 4,262,923, and that collision would silently
    overwrite a historical row with an unrelated one.

    Negating keeps the two spaces disjoint for good -- MySQL's ids are always
    positive -- and has the useful side effect that the sign says where a row
    came from. That still matters now the MySQL read is gone: those 5,389
    positive rows are the only copy of that history left.
    """
    since = _since(pg, "mines_page_view", full)
    res = pg.execute(text("""
        INSERT INTO usage_page_view (
            page_view_id, session_id, app_source, emp_id, page_path,
            referrer_path, viewed_at, time_spent_seconds, synced_at)
        SELECT -id, session_id, app_source, emp_id, page_path,
               referrer_path, viewed_at, time_spent_seconds, now()
          FROM mines_page_view
         WHERE viewed_at >= :since
        ON CONFLICT (page_view_id) DO UPDATE SET
            time_spent_seconds = EXCLUDED.time_spent_seconds,
            synced_at = now()
    """), {"since": since})
    high = pg.execute(text(
        "SELECT MAX(viewed_at) FROM mines_page_view "
        "WHERE viewed_at >= :since"), {"since": since}).scalar()
    n = res.rowcount or 0
    _mark(pg, "mines_page_view", high, n, None)
    return n


def run_once(pg: Session, full: bool = False) -> dict:
    """One pass. Commits, and says what it carried.

    `full` re-reads everything, which is what an empty mirror gets and what a
    rebuild asks for. Each table is committed separately: if page views fail,
    the sessions that already landed should stay landed rather than be rolled
    back into a gap.
    """
    out: dict = {"sessions": 0, "page_views": 0, "errors": []}

    empty = pg.execute(text("SELECT NOT EXISTS (SELECT 1 FROM usage_session)")).scalar()
    full = bool(full or empty)

    for name, fn, key in (("mines_user_session", _sync_sessions, "sessions"),
                          ("mines_page_view", _sync_page_views, "page_views")):
        try:
            out[key] += fn(pg, full)
            pg.commit()
        except Exception as exc:                        # noqa: BLE001
            pg.rollback()
            out["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
            logger.warning("usage sync failed for %s", name, exc_info=True)
            try:
                _mark(pg, name, None, 0, f"{type(exc).__name__}: {exc}")
                pg.commit()
            except Exception:                           # noqa: BLE001
                pg.rollback()
    return out


def freshness(pg: Session) -> dict:
    """How old the mirror is, for the screen to admit to.

    A figure whose age cannot be established is a figure nobody can defend,
    and this one is by design a little behind.

    Only the sources still being read are considered -- see SOURCES. The two
    retired MySQL rows are frozen at the pass that last read them, and taking
    the oldest across every row in the table would report the mirror as days
    stale forever.
    """
    rows = pg.execute(text("""
        SELECT source_table, watermark, last_run_at, last_rows, last_error
          FROM usage_sync_state
         WHERE source_table = ANY(:src)"""),
        {"src": list(SOURCES)}).mappings().all()
    if not rows:
        return {"ready": False, "seconds_old": None, "error": None}
    oldest = min((r["last_run_at"] for r in rows if r["last_run_at"]), default=None)
    err = next((r["last_error"] for r in rows if r["last_error"]), None)
    age = None
    if oldest is not None:
        age = pg.execute(text("SELECT EXTRACT(EPOCH FROM (now() - :t))"),
                         {"t": oldest}).scalar()
        age = int(age) if age is not None else None
    return {"ready": True, "seconds_old": age, "error": err}
