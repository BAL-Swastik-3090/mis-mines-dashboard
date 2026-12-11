"""Email Access — the scheduled Executive Summary's schedule and its list.

Sits behind the Access Control screen as its own tab, beside Sign-in Attempts,
because deciding who receives the mine's figures by mail is an ACCESS
decision. It is just not an access decision the roles screen can express: the
dashboard's permissions govern who may open a page, and an exported report has
left the dashboard. Nothing checks a permission once an attachment is in
somebody's inbox, and the attachment is the whole Executive Summary.

That is also why `report.email.manage` is marked sensitive in migration 150
while `report.email.view` is not. Reading the list tells you who gets the
report; holding the other one lets you add yourself, or anyone, to it.

── WHY THIS ROUTER HAS ITS OWN EMPLOYEE SEARCH ────────────────────────────
access.py already has one, at /api/access/employees. It is NOT reused, for two
reasons. It is gated on `access.users.view`, so reusing it would quietly make
every Email Access user a user-administration reader as well. And it does not
return the address, which is the single column this screen exists to read.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import mailer, report_email as svc, report_message

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/report-email", tags=["Email Access"])


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


def _require(request: Request, code: str, doing: str) -> None:
    held = getattr(request.state, "permissions", None) or set()
    if code not in held:
        raise HTTPException(403, f"You do not have permission to {doing}.")


def _report_key(report: str) -> str:
    if report not in svc.REPORTS:
        # Named rather than defaulted. A typo that silently became the
        # Executive Summary would be a schedule editing a report nobody chose.
        raise HTTPException(404, f"There is no report called '{report}'.")
    return report


# ------------------------------------------------------------------ the tab
@router.get("/overview")
def overview(request: Request,
             report: str = Query("executive_summary"),
             pg: Session = Depends(get_minehub_db)) -> dict:
    """Everything the Email Access tab shows, in one request.

    One call rather than five: the tab is read far more often than it is
    edited, and five round trips to draw one panel is the pattern that made
    the access map worth caching in the first place.
    """
    _require(request, svc.VIEW, "see the scheduled report settings")
    key = _report_key(report)

    schedule = svc.ensure_schedule(pg, key, _actor(request))
    sid = schedule["schedule_id"]

    return {
        "report": {"key": key, **svc.REPORTS[key]},
        "schedule": schedule,
        "circulations": svc.circulations(pg, sid),
        "recipients": svc.recipients(pg, sid),
        "runs": svc.runs(pg, sid, limit=20),
        "mail": mailer.describe(),
        "date_windows": [{"key": k, "label": v} for k, v in svc.DATE_WINDOWS.items()],
        "may_manage": svc.MANAGE in (getattr(request.state, "permissions", None) or set()),
    }


# ------------------------------------------------------------------ schedule
@router.put("/schedule")
def put_schedule(request: Request,
                 body: dict = Body(...),
                 report: str = Query("executive_summary"),
                 pg: Session = Depends(get_minehub_db)) -> dict:
    _require(request, svc.MANAGE, "change the scheduled report settings")
    key = _report_key(report)
    svc.ensure_schedule(pg, key, _actor(request))
    try:
        updated = svc.update_schedule(pg, key, body, _actor(request))
    except (ValueError, report_message.TemplateError) as exc:
        # TemplateError IS a ValueError, named here so the next reader knows a
        # bad placeholder comes back as a 400 with the wording to fix, not a
        # 500 the person can do nothing with.
        raise HTTPException(400, str(exc))
    logger.info("report-email schedule changed by %s: %s",
                _actor(request), sorted(body.keys()))
    return updated


# ---------------------------------------------------------------- recipients
@router.get("/employees")
def employees(request: Request,
              q: str = Query(""),
              pg: Session = Depends(get_minehub_db)) -> list[dict]:
    """Name or ID lookup for the add box, WITH the address where there is one.

    `email: null` is ordinary — most of the master has no address — and the
    screen offers a box to type one rather than hiding the person.
    """
    _require(request, svc.MANAGE, "add a recipient")
    return svc.search_employees(pg, q)


@router.post("/recipients")
def post_recipient(request: Request,
                   body: dict = Body(...),
                   report: str = Query("executive_summary"),
                   pg: Session = Depends(get_minehub_db)) -> dict:
    _require(request, svc.MANAGE, "add a recipient")
    key = _report_key(report)
    schedule = svc.ensure_schedule(pg, key, _actor(request))
    try:
        got = svc.add_recipient(
            pg, schedule["schedule_id"],
            email=body.get("email", ""),
            emp_id=body.get("emp_id"),
            display_name=body.get("display_name") or body.get("name"),
            kind=body.get("kind", "to"),
            source=body.get("source", "manual"),
            circulation_id=body.get("circulation_id"),
            who=_actor(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    logger.info("report-email recipient added by %s: %s",
                _actor(request), got.get("email"))
    return got


@router.delete("/recipients/{recipient_id}")
def delete_recipient(recipient_id: int,
                     request: Request,
                     report: str = Query("executive_summary"),
                     pg: Session = Depends(get_minehub_db)) -> dict:
    _require(request, svc.MANAGE, "remove a recipient")
    key = _report_key(report)
    schedule = svc.ensure_schedule(pg, key, _actor(request))
    try:
        out = svc.remove_recipient(pg, schedule["schedule_id"],
                                   recipient_id, _actor(request))
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    logger.info("report-email recipient %s removed by %s",
                recipient_id, _actor(request))
    return out


# ------------------------------------------------------------- circulations
# A CIRCULATION IS ONE OUTGOING MAIL. These exist because a mail has exactly
# one body: giving the HODs and management different words means two mails,
# not one mail with two notes in it.


@router.post("/circulations")
def post_circulation(request: Request,
                     body: dict = Body(...),
                     report: str = Query("executive_summary"),
                     pg: Session = Depends(get_minehub_db)) -> dict:
    _require(request, svc.MANAGE, "add a circulation")
    key = _report_key(report)
    schedule = svc.ensure_schedule(pg, key, _actor(request))
    try:
        got = svc.add_circulation(pg, schedule["schedule_id"],
                                  body.get("name", ""), _actor(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    logger.info("report-email circulation added by %s: %s",
                _actor(request), got.get("name"))
    return got


@router.patch("/circulations/{circulation_id}")
def patch_circulation(circulation_id: int,
                      request: Request,
                      body: dict = Body(...),
                      report: str = Query("executive_summary"),
                      pg: Session = Depends(get_minehub_db)) -> dict:
    _require(request, svc.MANAGE, "change a circulation")
    key = _report_key(report)
    schedule = svc.ensure_schedule(pg, key, _actor(request))
    try:
        got = svc.update_circulation(pg, schedule["schedule_id"],
                                     circulation_id, body, _actor(request))
    except (ValueError, report_message.TemplateError) as exc:
        raise HTTPException(400, str(exc))
    logger.info("report-email circulation %s changed by %s: %s",
                circulation_id, _actor(request), sorted(body))
    return got


@router.delete("/circulations/{circulation_id}")
def delete_circulation(circulation_id: int,
                       request: Request,
                       report: str = Query("executive_summary"),
                       pg: Session = Depends(get_minehub_db)) -> dict:
    """Delete a circulation AND everybody on it.

    Not a soft delete, unlike a recipient: the people go with it by ON DELETE
    CASCADE, which is the honest outcome of removing an audience. The count of
    who went is returned so the screen can say it out loud.
    """
    _require(request, svc.MANAGE, "remove a circulation")
    key = _report_key(report)
    schedule = svc.ensure_schedule(pg, key, _actor(request))
    try:
        out = svc.remove_circulation(pg, schedule["schedule_id"], circulation_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    logger.info("report-email circulation %s removed by %s (%s people)",
                circulation_id, _actor(request), out.get("removed_people"))
    return out


# --------------------------------------------------------------- mail check
@router.post("/test-connection")
def test_connection(request: Request,
                    body: dict = Body(default={}),
                    pg: Session = Depends(get_minehub_db)) -> dict:
    """Send a short message to ONE address, proving the SMTP path works.

    This is NOT the report. It carries no figures and renders nothing, so it
    answers one question only — can this platform reach the mail server with
    the credentials in .env and get a message delivered — and answers it
    without a browser, a render or an attachment in the way.

    Worth separating, because when the 14:00 mail does not arrive the first
    question is always which half failed.
    """
    _require(request, svc.MANAGE, "send a test message")
    addr = str(body.get("email") or "").strip()
    if not addr:
        raise HTTPException(400, "An address is required.")
    if not mailer.allowed(addr):
        doms = ", ".join(mailer.allowed_domains()) or "(none configured)"
        raise HTTPException(400, f"'{addr}' is outside the allowed domains ({doms}).")

    gaps = mailer.missing_config()
    if gaps:
        raise HTTPException(400, "Mail is not configured — missing " + ", ".join(gaps))

    who = _actor(request)
    html = (
        "<div style=\"font:14px/1.5 Segoe UI,Arial,sans-serif;color:#111\">"
        "<p><strong>Mail from the Kaliapani Mines Dashboard is working.</strong></p>"
        "<p>This is a connection test. It carries no production figures and "
        "no report is attached.</p>"
        f"<p style=\"color:#666\">Requested from Access Control → Email Access "
        f"by {who}.</p></div>")

    try:
        res = mailer.send(to=[addr],
                          subject="Kaliapani Mines Dashboard — mail test",
                          html=html)
    except (mailer.MailNotConfigured, mailer.MailAddressRefused) as exc:
        raise HTTPException(400, str(exc))

    if not res.ok:
        # Returned, not raised as a 500: the platform is fine, the mail server
        # said no, and the person needs to read what it said.
        raise HTTPException(502, f"The mail server refused it — {res.error}")

    logger.info("report-email test message sent to %s by %s", addr, who)
    return {"ok": True, "sent_to": res.accepted, "message_id": res.message_id}


def _from_line() -> str:
    """The From exactly as the recipient's client will show it."""
    d = mailer.describe()
    name, addr = (d.get("from_name") or "").strip(), (d.get("from_address") or "").strip()
    if not addr:
        return "— mail is not configured —"
    return f"{name} <{addr}>" if name else addr


@router.get("/preview")
def preview(request: Request,
            circulation_id: int | None = Query(None),
            report: str = Query("executive_summary"),
            pg: Session = Depends(get_minehub_db)) -> dict:
    """The subject and covering note exactly as they will be sent.

    Rendered by the same module the sender uses, over the window the next run
    will actually cover. A preview produced by a second code path is one that
    can disagree with the mail -- and it would disagree on the day somebody has
    just edited the wording, which is the day they are looking at it.
    """
    _require(request, svc.VIEW, "see the scheduled report settings")
    key = _report_key(report)
    schedule = svc.ensure_schedule(pg, key, _actor(request))
    label = svc.REPORTS[key]["label"]
    start, end = svc.window_for(schedule["date_window"])
    sid = schedule["schedule_id"]

    # Each circulation is its own mail, so each gets its own preview. With no
    # id, the first one -- which is what a report with only one has.
    circs = svc.circulations(pg, sid)
    if not circs:
        raise HTTPException(404, "This report has no circulation.")
    circ = next((c for c in circs if c["circulation_id"] == circulation_id),
                circs[0]) if circulation_id else circs[0]

    people = [r for r in svc.recipients(pg, sid)
              if r["circulation_id"] == circ["circulation_id"]]
    return {
        "circulation_id": circ["circulation_id"],
        "circulation": circ["name"],
        "subject": report_message.subject_for(circ, label, start, end),
        "html": report_message.body_for(circ, label, start, end),
        # describe() has no "from" key -- it carries from_name and
        # from_address separately. Asking for the wrong one printed an em
        # dash in the preview's From line, which read as "mail is not
        # configured" when it was.
        "from": _from_line(),
        "to": [r["email"] for r in people if r["active"] and r["deliverable"]
               and r["kind"] == "to"],
        "cc": [r["email"] for r in people if r["active"] and r["deliverable"]
               and r["kind"] == "cc"],
        "covers": {"from": start.isoformat(), "to": end.isoformat()},
        "placeholders": report_message.PLACEHOLDERS,
        "defaults": {"subject": report_message.DEFAULT_SUBJECT,
                     "body_html": report_message.DEFAULT_BODY},
        "using_default": {"subject": not (circ.get("subject") or "").strip(),
                          "body_html": not (circ.get("body_html") or "").strip()},
    }


@router.patch("/recipients/{recipient_id}")
def patch_recipient(recipient_id: int,
                    request: Request,
                    body: dict = Body(...),
                    report: str = Query("executive_summary"),
                    pg: Session = Depends(get_minehub_db)) -> dict:
    """Move a recipient between To and Cc, or onto a different mail.

    Both keep their place on the list rather than removing and re-adding,
    which would show everybody as having joined the distribution on the day
    somebody tidied it up.
    """
    _require(request, svc.MANAGE, "change a recipient")
    key = _report_key(report)
    schedule = svc.ensure_schedule(pg, key, _actor(request))
    sid = schedule["schedule_id"]
    out: dict = {}
    try:
        if "circulation_id" in body:
            out |= svc.set_circulation(pg, sid, recipient_id,
                                       int(body["circulation_id"]), _actor(request))
        if "kind" in body:
            out |= svc.set_kind(pg, sid, recipient_id,
                                body.get("kind", ""), _actor(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not out:
        raise HTTPException(400, "Nothing to change — send kind or circulation_id.")
    return out


@router.post("/send-now")
def send_now(request: Request,
             report: str = Query("executive_summary"),
             pg: Session = Depends(get_minehub_db)) -> dict:
    """Render and post the report right now, to the live list.

    THIS IS THE REAL THING, not a test. It renders the actual report and mails
    it to everybody on the list, which is the point: the only way to know the
    10:30 send works is to have done it once.

    It writes a run row with trigger_kind='manual', so it does NOT consume the
    scheduled day's idempotency key -- pressing this at 10:29 cannot cancel the
    10:30 send. See migration 150's unique index.

    Runs in the request thread. The render takes tens of seconds, which is slow
    for an endpoint and right for this one: the person pressed a button and
    needs to be told what happened, and a fire-and-forget that answered 202
    would put the answer somewhere they are not looking.
    """
    _require(request, svc.MANAGE, "send the report")
    key = _report_key(report)
    who = _actor(request)
    from datetime import date as _date
    from app.services import report_runner

    schedule = svc.ensure_schedule(pg, key, who)

    people = [r for r in svc.recipients(pg, schedule["schedule_id"])
              if r["active"] and r["deliverable"]]
    if not people:
        raise HTTPException(
            400, "Nobody on the list has a deliverable address, so there is "
                 "nowhere to send it.")
    # PER CIRCULATION, because each one is its own mail. A whole-list check
    # passes as soon as any single audience has somebody in To, and the mail
    # that is all-Cc then goes out anyway.
    live = {c["circulation_id"]: c for c in svc.circulations(pg, schedule["schedule_id"])}
    bad = []
    for cid, name in ((c["circulation_id"], c["name"]) for c in live.values()):
        if not live[cid]["enabled"]:
            continue
        mine = [r for r in people if r["circulation_id"] == cid]
        if mine and not any(r["kind"] == "to" for r in mine):
            bad.append(name)
    if bad:
        raise HTTPException(
            400, f"Everybody on {', '.join(bad)} is on Cc. Put at least one "
                 "recipient in To — a mail addressed only to Cc looks like a leak of "
                 "somebody else's correspondence.")
    gaps = mailer.missing_config()
    if gaps:
        raise HTTPException(400, "Mail is not configured — missing "
                                 + ", ".join(gaps))

    try:
        run_id = report_runner.enqueue(pg, schedule["schedule_id"],
                                       _date.today(), who)
    except report_runner.AlreadyRunning as exc:
        raise HTTPException(409, str(exc))

    logger.info("report send requested by %s: run %s", who, run_id)
    return {"ok": True, "run_id": run_id, "queued": True,
            "recipients": len(people)}


@router.get("/mail-config")
def mail_config(request: Request) -> dict:
    """Whether mail is usable. Carries no secret — see mailer.describe()."""
    _require(request, svc.VIEW, "see the scheduled report settings")
    return mailer.describe()
