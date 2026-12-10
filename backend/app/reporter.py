"""The reporter: wakes every minute, sends the report when its time arrives.

RUNS IN ITS OWN CONTAINER, not inside the API. Two reasons, and the second is
the one that matters.

  * Chromium is ~400 MB and holds hundreds of megabytes while it renders. The
    API serves the dashboard people are reading; a render spike must not come
    out of its memory.
  * The API runs `gunicorn --workers 2` (see backend/Dockerfile). A scheduler
    inside it would exist twice and send the mine's figures twice. The unique
    index in migration 150 would catch that — but a design whose correctness
    depends on a database constraint catching it is a design that is wrong and
    survives by luck.

WHY NOT cron, APScheduler OR REDIS. The whole job is "has the send time passed
today, and has today already been done". The second half is already answered,
correctly and atomically, by the unique index on (schedule_id, run_for) — so
the loop needs no lock, no job store and no new dependency. A missed minute is
recovered by the catch-up rule below rather than by a scheduler's misfire
grace, which is one more thing to get wrong.

THE CATCH-UP RULE. It does not ask "is it 10:30 now". It asks "has 10:30 passed
today, and is today's run still unclaimed" — so a container that was restarting
at 10:30, or was down for an hour, still sends when it comes back. The claim is
what stops it sending twice, not the clock.

CUT-OFF. It will not send a day's report arbitrarily late: past LATE_HOURS
after the send time, today is written off with a 'failed' row saying so. A
report that turns up at 23:00 saying "month to date" is read as the morning's
figures by somebody who has stopped looking at the clock.
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import time
from datetime import date, datetime, timedelta

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
logger = logging.getLogger("reporter")

# How long after the send time a day may still be sent. Four hours covers a
# container restart, a slow morning and a mail server that was briefly refusing.
LATE_HOURS = 4

# A failed attempt releases the idempotency key, so the loop would otherwise
# retry it on the very next tick and burn the window in a minute of retries.
RETRY_AFTER_MINUTES = 15

_stop = False


def _handle_stop(signum, _frame):
    global _stop
    logger.info("signal %s — finishing the current tick and stopping", signum)
    _stop = True


def _due(schedule: dict, now: datetime) -> bool:
    """Has today's send time passed, on a day this schedule covers?"""
    if not schedule.get("enabled"):
        return False
    if now.isoweekday() not in (schedule.get("days") or []):
        return False
    hh, mm = (schedule.get("send_at") or "14:00").split(":")[:2]
    due_at = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    if now < due_at:
        return False
    return now <= due_at + timedelta(hours=LATE_HOURS)


def _already_handled(pg, schedule_id: int, run_for: date) -> str | None:
    """'sent'/'running' if today is spoken for, else None.

    A FAILED row does not count as handled — that is what makes a retry
    possible — but it is not retried immediately either; see RETRY_AFTER.
    """
    from sqlalchemy import text
    row = pg.execute(text("""
        SELECT status, started_at
          FROM minehub.report_run
         WHERE schedule_id = :s AND run_for = :d AND trigger_kind = 'schedule'
         ORDER BY started_at DESC
         LIMIT 1"""), {"s": schedule_id, "d": run_for}).mappings().first()
    if not row:
        return None
    if row["status"] in ("sent", "running"):
        return row["status"]
    age = datetime.now(row["started_at"].tzinfo) - row["started_at"]
    if age < timedelta(minutes=RETRY_AFTER_MINUTES):
        return "failed-recently"
    return None


def tick() -> None:
    from app.minehub_db import SessionLocal
    from app.services import report_email as svc, report_runner

    now = datetime.now()
    with SessionLocal() as pg:
        # ASKS FIRST, SCHEDULE SECOND. Somebody is sitting in front of the
        # screen waiting for a Send now to happen; the schedule is not going
        # anywhere. Each is already claimed by take_queued, so run_once works
        # the row in place rather than claiming a second one.
        for q in report_runner.take_queued(pg):
            logger.info("manual send asked for by %s — run %s",
                        q["started_by"], q["run_id"])
            try:
                out = report_runner.run_once(
                    pg, trigger="manual", who=q["started_by"] or "unknown",
                    today=q["run_for"], existing_run_id=q["run_id"])
                logger.info("manual run %s: sent %s bytes to %s recipients",
                            out.run_id, out.bytes, out.recipients)
            except Exception:
                # run_once has already written the reason onto the row, which
                # is what the person watching the screen will read.
                logger.exception("manual run %s failed", q["run_id"])

        for key in svc.REPORTS:
            schedule = svc.get_schedule(pg, key)
            if not schedule or not _due(schedule, now):
                continue
            handled = _already_handled(pg, schedule["schedule_id"], now.date())
            if handled:
                logger.debug("%s: today is %s", key, handled)
                continue
            logger.info("%s: due — sending", key)
            try:
                out = report_runner.run_once(pg, trigger="schedule",
                                             who="scheduler", report_key=key,
                                             today=now.date())
                logger.info("%s: sent, run %s, %s bytes to %s recipients",
                            key, out.run_id, out.bytes, out.recipients)
            except report_runner.AlreadyRunning:
                logger.info("%s: another worker has today", key)
            except Exception:
                # Already recorded as a failed run row by run_once. Swallowed
                # here on purpose: one bad morning must not take the loop down
                # and silence every morning after it.
                logger.exception("%s: this attempt failed", key)


def main() -> int:
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    from app.config import get_settings
    settings = get_settings()
    every = max(15, int(settings.report_tick_seconds or 60))
    logger.info("reporter up — checking every %ss, dashboard at %s",
                every, settings.report_dashboard_url)

    while not _stop:
        started = time.monotonic()
        try:
            tick()
        except Exception:
            # The database was unreachable, or something else outside one
            # report's run. Logged and slept through; the next tick retries.
            logger.exception("tick failed")
        slept = time.monotonic() - started
        for _ in range(int(max(0.0, every - slept))):
            if _stop:
                break
            time.sleep(1)

    logger.info("reporter stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
