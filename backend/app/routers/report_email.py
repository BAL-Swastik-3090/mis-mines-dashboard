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
from app.services import mailer, report_email as svc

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
    except ValueError as exc:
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


@router.get("/mail-config")
def mail_config(request: Request) -> dict:
    """Whether mail is usable. Carries no secret — see mailer.describe()."""
    _require(request, svc.VIEW, "see the scheduled report settings")
    return mailer.describe()
