"""One attempt at sending the report, and the row that proves it happened.

THE ORDER MATTERS, AND IT IS THIS:

    claim the day  ->  render  ->  check the file  ->  mail  ->  close the row

The row is written FIRST, before anything is rendered. A worker that dies
mid-render leaves a 'running' row somebody can see, not silence. Silence is
the failure mode this whole table exists to prevent: an email that does not
arrive looks exactly like one you have not read yet.

THE CLAIM IS THE IDEMPOTENCY KEY, not a flag. migration 150's unique index
covers (schedule_id, run_for) for scheduled runs in 'running' or 'sent'. Two
workers that wake together both try to INSERT; Postgres lets one in and
refuses the other, so the mine's figures cannot go out twice. A FAILED run
releases the key, which is what makes a retry possible without making a
double-send possible.

THE FILE IS CHECKED BEFORE THE MAIL GOES. A plausible-looking email carrying a
blank report is worse than a failure, because nobody reports it.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services import (mailer, report_email as svc,
                          report_message, report_render)

logger = logging.getLogger(__name__)


class AlreadyRunning(RuntimeError):
    """Another worker holds this day. Not an error — the point of the index."""


@dataclass
class Outcome:
    run_id: int | None
    status: str
    bytes: int = 0
    recipients: int = 0
    error: str | None = None


def _claim(pg: Session, schedule_id: int, run_for: date,
           trigger: str, who: str) -> int:
    try:
        rid = pg.execute(text("""
            INSERT INTO minehub.report_run
                   (schedule_id, run_for, trigger_kind, status, started_by)
            VALUES (:s, :d, :t, 'running', :w)
            RETURNING run_id"""),
            {"s": schedule_id, "d": run_for, "t": trigger, "w": who}).scalar()
        pg.commit()
        return int(rid)
    except IntegrityError:
        pg.rollback()
        raise AlreadyRunning(
            f"a run for {run_for} is already under way or has already been sent")


def enqueue(pg: Session, schedule_id: int, run_for: date, who: str) -> int:
    """Ask for a send. Written by the API, picked up by the reporter.

    The API cannot render -- Chromium lives in the reporter container, which is
    the whole point of that container -- so the button asks rather than does.
    See migration 165.
    """
    try:
        rid = pg.execute(text("""
            INSERT INTO minehub.report_run
                   (schedule_id, run_for, trigger_kind, status, started_by)
            VALUES (:s, :d, 'manual', 'queued', :w)
            RETURNING run_id"""),
            {"s": schedule_id, "d": run_for, "w": who}).scalar()
        pg.commit()
        return int(rid)
    except IntegrityError:
        pg.rollback()
        raise AlreadyRunning(
            "a send is already under way — wait for it to finish before "
            "asking for another")


def take_queued(pg: Session, limit: int = 1) -> list[dict]:
    """Queued asks, moved to 'running' by whoever gets there first.

    The UPDATE ... RETURNING is the claim: two reporters cannot both take the
    same row, because the second one's WHERE no longer matches.

    `attempt` is NOT touched. It defaults to 1 in migration 150 -- a queued row
    is already "attempt 1", and incrementing on the first claim would record
    every send as its own retry.
    """
    rows = pg.execute(text("""
        UPDATE minehub.report_run
           SET status = 'running'
         WHERE run_id IN (
               SELECT run_id FROM minehub.report_run
                WHERE status = 'queued'
                ORDER BY started_at
                LIMIT :lim
                FOR UPDATE SKIP LOCKED)
     RETURNING run_id, schedule_id, run_for, started_by"""),
        {"lim": limit}).mappings().all()
    pg.commit()
    return [dict(r) for r in rows]


def _close(pg: Session, run_id: int, status: str, *, nbytes: int = 0,
           recipients: int = 0, error: str | None = None) -> None:
    # The CHECK refuses a failed run with no error text, so never let an empty
    # string through — a failure nobody can read is the thing it guards.
    if status == "failed" and not (error or "").strip():
        error = "failed with no reason recorded"
    pg.execute(text("""
        UPDATE minehub.report_run
           SET status = :st, finished_at = now(), bytes = :b,
               recipients = :r, error = :e
         WHERE run_id = :id"""),
        {"st": status, "b": nbytes or None, "r": recipients or None,
         "e": (error or None), "id": run_id})
    pg.commit()


# The covering note and the subject line are rendered by report_message, which
# is also what the screen previews and what validates an edit. One renderer, so
# the preview cannot differ from what is actually posted.


def run_once(pg: Session, *, trigger: str, who: str,
             report_key: str = "executive_summary",
             today: date | None = None,
             existing_run_id: int | None = None) -> Outcome:
    """Render the report and post it. One attempt, fully accounted for."""
    today = today or date.today()
    report = svc.REPORTS[report_key]
    schedule = svc.get_schedule(pg, report_key)
    if not schedule:
        raise RuntimeError("there is no schedule for this report")

    start, end = svc.window_for(schedule["date_window"], today)

    # The business day a scheduled run belongs to, which is what the unique
    # index is keyed on. A manual send is keyed on the same day but carries a
    # different trigger_kind, so it does not consume the schedule's key —
    # pressing Send now at 10:29 must not cancel the 10:30 send.
    # An already-claimed row (the reporter working a queued ask) is worked in
    # place; anything else claims the day for itself here.
    run_id = (existing_run_id if existing_run_id is not None
              else _claim(pg, schedule["schedule_id"], today, trigger, who))

    try:
        people = [r for r in svc.recipients(pg, schedule["schedule_id"])
                  if r["active"] and r["deliverable"]]
        if not people:
            raise RuntimeError(
                "nobody on the list has a deliverable address, so there is "
                "nowhere to send it")

        gaps = mailer.missing_config()
        if gaps:
            raise RuntimeError("mail is not configured — missing "
                               + ", ".join(gaps))

        # ── ONE RENDER, MANY MAILS ──────────────────────────────────────────
        # A mail has one body, so two audiences in different words are two
        # mails. The ATTACHMENT is the expensive half -- about thirty-five
        # seconds of headless Chromium for ~1.1 MB -- and it is identical for
        # every audience, so it is produced once here and the same bytes go on
        # each message. Three circulations cost three SMTP conversations.
        logger.info("report run %s: rendering %s for %s..%s",
                    run_id, report_key, start, end)
        out = report_render.render(pg, schedule, report,
                                   start.isoformat(), end.isoformat())
        attach = [mailer.Attachment(filename=out.filename,
                                    content=out.html, mime="text/html")]

        label = report["label"]
        by_circ: dict[int, list[dict]] = {}
        for r in people:
            by_circ.setdefault(r["circulation_id"], []).append(r)

        sent_to: list[str] = []
        failures: list[str] = []
        skipped: list[str] = []

        for circ in svc.circulations(pg, schedule["schedule_id"]):
            cid = circ["circulation_id"]
            mine = by_circ.get(cid, [])
            if not circ["enabled"]:
                if mine:
                    skipped.append(f"{circ['name']} (switched off)")
                continue
            if not mine:
                # Not a failure. An audience that has been emptied is a list
                # nobody has got round to deleting, and refusing to send the
                # OTHER circulations because of it would be absurd.
                skipped.append(f"{circ['name']} (nobody on it)")
                continue

            to = [r["email"] for r in mine if r["kind"] == "to"]
            cc = [r["email"] for r in mine if r["kind"] == "cc"]
            if not to:
                # Everyone was a cc. Send to them rather than refusing: a
                # circulation with no To: is a quirk of the list, not a reason
                # to withhold the report from it.
                to, cc = cc, []

            res = mailer.send(
                to=to, cc=cc,
                subject=report_message.subject_for(circ, label, start, end),
                html=report_message.body_for(circ, label, start, end),
                text=report_message.plain_for(circ, label, start, end),
                attachments=attach)

            if res.ok:
                got = list(res.accepted or (to + cc))
                sent_to += got
                logger.info("report run %s: %s -> %d address(es)",
                            run_id, circ["name"], len(got))
            else:
                failures.append(f"{circ['name']}: {res.error}")
                logger.error("report run %s: %s refused — %s",
                             run_id, circ["name"], res.error)

        # A PARTIAL SEND IS A FAILURE, and names which audience missed out.
        # Recording it as sent because two of three arrived is how somebody
        # concludes from a green row that everybody has the figures.
        if failures:
            raise RuntimeError(
                "the mail server refused " + "; ".join(failures)
                + (f" (delivered to {len(sent_to)} other address(es))"
                   if sent_to else ""))
        if not sent_to:
            raise RuntimeError(
                "no circulation had anybody to send to — "
                + ("; ".join(skipped) if skipped else "the list is empty"))
        if skipped:
            logger.info("report run %s: skipped %s", run_id, "; ".join(skipped))

        _close(pg, run_id, "sent", nbytes=len(out.html),
               recipients=len(sent_to))
        logger.info("report run %s: sent %s bytes to %s",
                    run_id, len(out.html), ", ".join(sent_to))
        return Outcome(run_id=run_id, status="sent", bytes=len(out.html),
                       recipients=len(sent_to))

    except Exception as exc:
        # Recorded, then re-raised. The row is the part that outlives the
        # process; the raise is what the caller shows the person who pressed
        # the button.
        _close(pg, run_id, "failed", error=str(exc)[:2000])
        logger.exception("report run %s failed", run_id)
        raise
