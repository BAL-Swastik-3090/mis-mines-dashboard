"""The scheduled Executive Summary: its schedule, its list, and its history.

Two callers share this module, and that is the reason it exists rather than
living in the router:

  * the Email Access tab, which reads and edits;
  * the scheduler, which reads the same schedule and writes the same run rows.

If the scheduler kept its own copy of "who is on the list" the two would
eventually disagree, and the screen would be showing a list the 14:00 mail no
longer used.

See migration 150 for why a recipient is not just an address, why removal is a
flag, and why report_run's unique index is an idempotency key rather than
bookkeeping.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import mailer, report_message

logger = logging.getLogger(__name__)

# The ONE report this renders today. A key, never a URL: see migration 150 on
# why a scheduler that fetches a caller's URL is an SSRF engine. Adding a
# report means adding it here AND relaxing chk_report_schedule_key, in the
# same change.
REPORTS: dict[str, dict[str, str]] = {
    "executive_summary": {
        "label": "Executive Summary",
        "path": "/executive-summary",
        "root": "#executive-summary-section",
        "stem": "kaliapani-executive-summary",
    },
}

# ── THE OPENING VIEW ────────────────────────────────────────────────────────
# A downloaded export opens on whatever the person who clicked Export was
# looking at, which is right for a download and wrong for a schedule: at 14:00
# there is no such person, so the state would be nobody's choice.
#
# The mine's rule is EVERY LOCATION AND EVERY FURNACE. The reader narrows it
# themselves once the file is open — the chart in the mail is live, so filtering
# costs them nothing and the file carries all the rows either way.
#
# `picked: []` is not "no furnaces". The chart reads an empty set as every
# furnace the location has (PlantOutputTrendChart.tsx:101-104). Spelling it as
# the empty list is the component's own idiom, not an oversight.
#
# These three vocabularies mirror frontend/src/lib/plantOutputTrend.ts. They are
# written out rather than imported because Python cannot read the TS module, and
# a value this validator does not know is REFUSED rather than passed through —
# a bad `param` would otherwise reach the renderer and draw an empty axis.
PLANT_CODES = {"ALL", "1100", "1110"}          # PLANT_ALL / PLANT_BAL / PLANT_SUK
PARAM_KEYS = {"cr", "si", "c", "p", "s"}       # PLANT_OUTPUT_PARAMS
MAX_PICKED = 24                                # 2 plants x 5 furnaces, with room

DEFAULT_VIEW: dict[str, Any] = {
    "plant_output": {"loc": "ALL", "picked": [], "param": "cr"},
}

DATE_WINDOWS = {
    "mtd_to_last_completed":
        "Month to date, ending on the last day that has ended",
    "previous_day":
        "The previous day only",
}

VIEW = "report.email.view"
MANAGE = "report.email.manage"

# The employee master. The same view the rest of the platform moved to on
# 7 December 2026 — it carries HR's corrected addresses, where the raw SAP
# table carries the sync's.
EMP_TBL = "balcorpdb.v_employee_master"


# ----------------------------------------------------------------- schedules
def get_schedule(pg: Session, report_key: str = "executive_summary") -> dict | None:
    row = pg.execute(text("""
        SELECT schedule_id, report_key, send_at, days, date_window, view_state,
               enabled, created_by, created_at, updated_by, updated_at
          FROM minehub.report_schedule
         WHERE report_key = :k"""), {"k": report_key}).mappings().first()
    if not row:
        return None
    d = dict(row)
    d["send_at"] = d["send_at"].strftime("%H:%M") if d["send_at"] else None
    d["days"] = list(d["days"] or [])
    # NULL means "never set", not "no view". Both the screen and the renderer
    # get a concrete state, so neither has to carry its own idea of a default
    # and the two cannot drift apart.
    d["view_state"] = _clean_view_state(d.get("view_state"))
    return d


def ensure_schedule(pg: Session, report_key: str, who: str) -> dict:
    """The schedule row, created disabled if it is not there yet.

    The screen should open on something rather than on an empty state that
    makes the reader wonder whether the feature is installed. Created DISABLED
    (migration 150's default), so opening the tab never starts sending mail.
    """
    got = get_schedule(pg, report_key)
    if got:
        return got
    pg.execute(text("""
        INSERT INTO minehub.report_schedule (report_key, send_at, created_by, updated_by)
        VALUES (:k, '14:00', :w, :w)
        ON CONFLICT (report_key) DO NOTHING"""), {"k": report_key, "w": who})
    pg.commit()
    got = get_schedule(pg, report_key)  # type: ignore[assignment]
    # A schedule with no circulation has nowhere to put a recipient, and the
    # screen would show an Add button that cannot work. Migration 175 seeds
    # one for every schedule that existed when it ran; this covers a schedule
    # created AFTER it, which is the first run on a new environment.
    if got:
        ensure_circulation(pg, got["schedule_id"], who)
    return got  # type: ignore[return-value]


def ensure_circulation(pg: Session, schedule_id: int, who: str) -> None:
    pg.execute(text("""
        INSERT INTO minehub.report_circulation
               (schedule_id, name, sort_order, created_by)
        SELECT :s, 'Main circulation', 1, :w
         WHERE NOT EXISTS (SELECT 1 FROM minehub.report_circulation
                            WHERE schedule_id = :s)"""),
        {"s": schedule_id, "w": who})
    pg.commit()


def update_schedule(pg: Session, report_key: str, body: dict, who: str) -> dict:
    """Change the time, the days, the window or the opening view.

    Only the keys actually present are touched, so a screen that knows about
    four fields cannot blank a fifth it has never heard of.

    The SUBJECT and the COVERING NOTE are no longer here. They belong to a
    circulation -- see migration 175 -- because a report may go out to two
    audiences in different words, and a mail has only one body.
    """
    sets, params = [], {"k": report_key, "w": who}

    if "send_at" in body:
        sets.append("send_at = CAST(:send_at AS TIME)")
        params["send_at"] = _clean_time(body["send_at"])
    if "days" in body:
        days = _clean_days(body["days"])
        sets.append("days = CAST(:days AS SMALLINT[])")
        params["days"] = "{" + ",".join(str(d) for d in days) + "}"
    if "date_window" in body:
        w = str(body["date_window"] or "").strip()
        if w not in DATE_WINDOWS:
            raise ValueError(f"Unknown date window '{w}'.")
        sets.append("date_window = :dw")
        params["dw"] = w
    if "view_state" in body:
        # Validated, not trusted. This JSON is handed to the renderer, which
        # hands it to the chart; a value the chart does not recognise draws an
        # empty frame and the first anyone knows of it is the 14:00 mail.
        sets.append("view_state = CAST(:vs AS JSONB)")
        params["vs"] = json.dumps(_clean_view_state(body["view_state"]))
    # A caller still sending the wording here is one that has not been
    # updated, and silently ignoring it would let somebody edit the note on an
    # old screen and watch the change not happen.
    for gone in ("subject", "body_html"):
        if gone in body:
            raise ValueError(
                "The subject and the covering note now belong to a "
                "circulation, not to the schedule. Save them through "
                "/report-email/circulations/{id}.")
    if "enabled" in body:
        sets.append("enabled = :en")
        params["en"] = bool(body["enabled"])

    if not sets:
        return get_schedule(pg, report_key)  # type: ignore[return-value]

    sets += ["updated_by = :w", "updated_at = now()"]
    pg.execute(text(f"""UPDATE minehub.report_schedule
                           SET {', '.join(sets)}
                         WHERE report_key = :k"""), params)
    pg.commit()
    return get_schedule(pg, report_key)  # type: ignore[return-value]


def _clean_view_state(v: Any) -> dict:
    """The opening view, filled in and checked against the chart's vocabulary.

    Anything missing falls back to DEFAULT_VIEW — all locations, all furnaces,
    Cr%. Anything PRESENT but unrecognised is an error, not a silent fallback:
    a typo in a furnace key that quietly became "all furnaces" would send a
    report nobody asked for and look like it had worked.
    """
    if v in (None, "", {}):
        return json.loads(json.dumps(DEFAULT_VIEW))      # a fresh copy
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            raise ValueError("The opening view is not valid JSON.")
    if not isinstance(v, dict):
        raise ValueError("The opening view must be an object.")

    po = v.get("plant_output") or {}
    if not isinstance(po, dict):
        raise ValueError("plant_output must be an object.")

    loc = str(po.get("loc") or "ALL").strip().upper()
    if loc not in PLANT_CODES:
        raise ValueError(f"Unknown location '{loc}'.")

    param = str(po.get("param") or "cr").strip().lower()
    if param not in PARAM_KEYS:
        raise ValueError(f"Unknown parameter '{param}'.")

    raw = po.get("picked")
    if raw in (None, ""):
        raw = []
    if not isinstance(raw, (list, tuple)):
        raise ValueError("picked must be a list of furnace keys.")
    picked: list[str] = []
    for item in raw:
        key = str(item or "").strip()
        if not key:
            continue
        # "plant:furnace" — both plants have an F1, so a bare furnace name
        # would name two different furnaces. See the chart's header.
        if key.count(":") != 1 or not all(part.strip() for part in key.split(":")):
            raise ValueError(f"Furnace key '{key}' is not plant:furnace.")
        if key not in picked:
            picked.append(key)
    if len(picked) > MAX_PICKED:
        raise ValueError(f"At most {MAX_PICKED} furnaces may be pinned.")

    return {"plant_output": {"loc": loc, "picked": picked, "param": param}}


def _clean_time(v: Any) -> str:
    s = str(v or "").strip()
    try:
        hh, mm = s.split(":")[:2]
        h, m = int(hh), int(mm)
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError
    except Exception:
        raise ValueError(f"'{v}' is not a time of day (expected HH:MM).")
    return f"{h:02d}:{m:02d}"


def _clean_days(v: Any) -> list[int]:
    try:
        days = sorted({int(x) for x in (v or [])})
    except Exception:
        raise ValueError("Days must be numbers, 1 (Monday) to 7 (Sunday).")
    if not days or any(d < 1 or d > 7 for d in days):
        raise ValueError("Pick at least one day, numbered 1 (Monday) to 7 (Sunday).")
    return days


# ---------------------------------------------------------------- recipients
def recipients(pg: Session, schedule_id: int,
               include_removed: bool = False) -> list[dict]:
    rows = pg.execute(text(f"""
        SELECT r.recipient_id, r.circulation_id, c.name AS circulation,
               r.emp_id, r.email, r.display_name, r.kind, r.source,
               r.active, r.added_by, r.added_at, r.removed_by, r.removed_at
          FROM minehub.report_recipient r
          JOIN minehub.report_circulation c USING (circulation_id)
         WHERE r.schedule_id = :s {'' if include_removed else 'AND r.active'}
         ORDER BY c.sort_order, c.circulation_id,
                  r.active DESC, r.kind, lower(r.email)"""),
        {"s": schedule_id}).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        # The allowlist can be tightened after somebody was added. Saying so
        # on the row is how the screen can show it rather than the person
        # finding out from a failed 14:00 send.
        d["deliverable"] = mailer.allowed(d["email"])
        out.append(d)
    return out


def add_recipient(pg: Session, schedule_id: int, *, email: str,
                  emp_id: str | None, display_name: str | None,
                  kind: str, source: str, who: str,
                  circulation_id: int | None = None) -> dict:
    addr = (email or "").strip()
    if not addr:
        raise ValueError("An address is required.")
    if not mailer.allowed(addr):
        doms = ", ".join(mailer.allowed_domains()) or "(none configured)"
        raise ValueError(
            f"'{addr}' is outside the allowed domains ({doms}). The exported "
            "report carries production and cost figures, and nothing checks "
            "permissions once it has been mailed.")
    kind = (kind or "to").strip().lower()
    if kind not in {"to", "cc"}:
        raise ValueError("A recipient is either 'to' or 'cc'.")
    source = (source or "manual").strip().lower()
    if source not in {"master", "manual"}:
        raise ValueError("source must be 'master' or 'manual'.")
    if source == "master" and not (emp_id or "").strip():
        raise ValueError("An address taken from the employee master needs its emp_id.")

    # WHICH MAIL they are on. Defaulted to the report's first circulation so
    # an older caller, and a report that has only ever had one, both still
    # work without naming it.
    cid = circulation_id or pg.execute(text("""
        SELECT min(circulation_id) FROM minehub.report_circulation
         WHERE schedule_id = :s"""), {"s": schedule_id}).scalar()
    if not cid:
        raise ValueError("This report has no circulation to add anybody to.")
    owner = pg.execute(text(
        "SELECT schedule_id FROM minehub.report_circulation "
        "WHERE circulation_id = :c"), {"c": cid}).scalar()
    if owner != schedule_id:
        raise ValueError("That circulation belongs to a different report.")

    # SCHEDULE-WIDE, not per circulation. Two circulations both holding one
    # address means that person receives the same report twice, under two
    # different covering notes, and reasonably concludes one of them is wrong.
    existing = pg.execute(text("""
        SELECT c.name FROM minehub.report_recipient r
          JOIN minehub.report_circulation c USING (circulation_id)
         WHERE r.schedule_id = :s AND lower(r.email) = lower(:e) AND r.active"""),
        {"s": schedule_id, "e": addr}).scalar()
    if existing:
        raise ValueError(f"{addr} is already on the list, under {existing}.")

    rid = pg.execute(text("""
        INSERT INTO minehub.report_recipient
               (schedule_id, circulation_id, emp_id, email, display_name,
                kind, source, added_by)
        VALUES (:s, :c, :emp, :e, :n, :k, :src, :w)
        RETURNING recipient_id"""),
        {"s": schedule_id, "c": cid,
         "emp": (emp_id or "").strip() or None, "e": addr,
         "n": (display_name or "").strip() or None, "k": kind,
         "src": source, "w": who}).scalar()
    pg.commit()
    return {"recipient_id": rid, "email": addr, "circulation_id": cid}


def remove_recipient(pg: Session, schedule_id: int, recipient_id: int,
                     who: str) -> dict:
    """Mark a recipient removed. The row STAYS — see migration 150."""
    n = pg.execute(text("""
        UPDATE minehub.report_recipient
           SET active = FALSE, removed_by = :w, removed_at = now()
         WHERE recipient_id = :r AND schedule_id = :s AND active"""),
        {"r": recipient_id, "s": schedule_id, "w": who}).rowcount
    pg.commit()
    if not n:
        raise ValueError("That recipient is not on the list.")
    return {"ok": True}


def set_kind(pg: Session, schedule_id: int, recipient_id: int,
             kind: str, who: str) -> dict:
    """Move somebody between To and Cc.

    A separate operation rather than remove-and-re-add: re-adding would close
    the original row and open a new one, so the list would show everybody as
    having joined the distribution on the day somebody tidied the Cc field.
    """
    k = (kind or "").strip().lower()
    if k not in {"to", "cc"}:
        raise ValueError("A recipient is either 'to' or 'cc'.")
    n = pg.execute(text("""
        UPDATE minehub.report_recipient
           SET kind = :k
         WHERE recipient_id = :r AND schedule_id = :s AND active"""),
        {"k": k, "r": recipient_id, "s": schedule_id}).rowcount
    pg.commit()
    if not n:
        raise ValueError("That recipient is not on the list.")
    logger.info("recipient %s moved to %s by %s", recipient_id, k.upper(), who)
    return {"recipient_id": recipient_id, "kind": k}


def search_employees(pg: Session, term: str, limit: int = 60) -> list[dict]:
    """Name or ID lookup for the add-recipient box, WITH the address.

    Of the 959 people on the master who are not Withdrawn, 414 carry an email
    and 545 do not. So `email: null` here is the ORDINARY case, not an error,
    and the screen offers the box to type one instead of hiding the person.

    ILIKE rather than LIKE: Postgres is case-sensitive where MySQL was not,
    and a LIKE carried over unchanged matches nothing typed in the wrong case.

    DEPARTMENT is matched too, by PREFIX, because the real request is "copy in
    the IT team" and typing seven names to express that is not a search. The
    prefix is what keeps it usable: "IT" as a substring appears inside
    SECURITY, QUALITY INSPECTION TESTIN and a dozen others, so a %term% over
    department would answer "IT" with most of the mine. As a prefix it answers
    with the 7-person IT department, and INFORMATION & TECHNOLOGY -- a
    separate department of 24 -- stays one keystroke away under "INFO".

    The ORDER BY is doing real work, not tidying. "IT" also matches AMIT and
    SMITH through the name substring, so without it the seven people actually
    wanted sit scattered down a list of sixty. Department matches lead, then
    people who HAVE an address -- somebody without one cannot be picked at all
    until it is typed in, so they belong at the bottom of a list, not the top.
    """
    t = (term or "").strip()
    if len(t) < 2:
        return []
    rows = pg.execute(text(f"""
        SELECT empid AS emp_id, empname AS name, department, designation,
               email, status
          FROM {EMP_TBL}
         WHERE (empid ILIKE :like OR empname ILIKE :like
                OR department ILIKE :starts)
           AND (status IS NULL OR status <> 'Withdrawn')
         ORDER BY (department ILIKE :starts) DESC,
                  (email IS NOT NULL AND upper(btrim(email)) <> 'NA') DESC,
                  department, empname
         LIMIT :lim"""),
        {"like": f"%{t}%", "starts": f"{t}%", "lim": limit}).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        addr = (d.get("email") or "").strip()
        # 'NA' is a real value in this column, and it is not an address.
        if addr.upper() == "NA":
            addr = ""
        d["email"] = addr or None
        d["deliverable"] = bool(addr) and mailer.allowed(addr)
        out.append(d)
    return out


# ------------------------------------------------------------- circulations
# A CIRCULATION IS ONE OUTGOING MAIL: its own subject, covering note, To and
# Cc. A report may have several, because a mail has exactly one body and the
# mine wants different words for the HODs and for management.
#
# What does NOT multiply is the render. The runner produces the attachment
# once per run and gives the same bytes to every circulation -- three
# audiences cost three SMTP conversations, not three headless browsers.

def circulations(pg: Session, schedule_id: int) -> list[dict]:
    rows = pg.execute(text("""
        SELECT c.circulation_id, c.name, c.subject, c.body_html,
               c.sort_order, c.enabled, c.created_by, c.created_at,
               c.updated_by, c.updated_at,
               count(r.recipient_id) FILTER (WHERE r.active)              AS people,
               count(r.recipient_id) FILTER (WHERE r.active
                                               AND r.kind = 'to')         AS to_count,
               count(r.recipient_id) FILTER (WHERE r.active
                                               AND r.kind = 'cc')         AS cc_count
          FROM minehub.report_circulation c
          LEFT JOIN minehub.report_recipient r USING (circulation_id)
         WHERE c.schedule_id = :s
         GROUP BY c.circulation_id
         ORDER BY c.sort_order, c.circulation_id"""),
        {"s": schedule_id}).mappings().all()
    return [dict(r) for r in rows]


def add_circulation(pg: Session, schedule_id: int, name: str, who: str) -> dict:
    n = (name or "").strip()
    if not n:
        raise ValueError("A circulation needs a name — it is how you tell them apart.")
    if len(n) > 80:
        raise ValueError("That name is too long; 80 characters is the limit.")
    clash = pg.execute(text("""
        SELECT 1 FROM minehub.report_circulation
         WHERE schedule_id = :s AND lower(btrim(name)) = lower(btrim(:n))"""),
        {"s": schedule_id, "n": n}).scalar()
    if clash:
        raise ValueError(f"There is already a circulation called {n}.")
    nxt = pg.execute(text(
        "SELECT coalesce(max(sort_order), 0) + 1 FROM minehub.report_circulation "
        "WHERE schedule_id = :s"), {"s": schedule_id}).scalar()
    cid = pg.execute(text("""
        INSERT INTO minehub.report_circulation
               (schedule_id, name, sort_order, created_by)
        VALUES (:s, :n, :o, :w) RETURNING circulation_id"""),
        {"s": schedule_id, "n": n, "o": nxt, "w": who}).scalar()
    pg.commit()
    return {"circulation_id": cid, "name": n}


def update_circulation(pg: Session, schedule_id: int, circulation_id: int,
                       body: dict, who: str) -> dict:
    """Partial. Only the keys present are touched."""
    sets, args = [], {"c": circulation_id, "s": schedule_id, "w": who}

    if "name" in body:
        n = (body.get("name") or "").strip()
        if not n:
            raise ValueError("A circulation needs a name.")
        clash = pg.execute(text("""
            SELECT 1 FROM minehub.report_circulation
             WHERE schedule_id = :s AND circulation_id <> :c
               AND lower(btrim(name)) = lower(btrim(:n))"""),
            {"s": schedule_id, "c": circulation_id, "n": n}).scalar()
        if clash:
            raise ValueError(f"There is already a circulation called {n}.")
        sets.append("name = :n"); args["n"] = n

    if "subject" in body:
        sets.append("subject = :sub")
        args["sub"] = report_message.validate(
            body.get("subject"), what="subject", limit=report_message.MAX_SUBJECT)

    if "body_html" in body:
        sets.append("body_html = :bod")
        args["bod"] = report_message.validate(
            body.get("body_html"), what="covering note", limit=report_message.MAX_BODY)

    if "enabled" in body:
        sets.append("enabled = :en"); args["en"] = bool(body.get("enabled"))

    if not sets:
        return one_circulation(pg, schedule_id, circulation_id)

    sets += ["updated_by = :w", "updated_at = now()"]
    n_ = pg.execute(text(
        f"UPDATE minehub.report_circulation SET {', '.join(sets)} "
        "WHERE circulation_id = :c AND schedule_id = :s"), args).rowcount
    pg.commit()
    if not n_:
        raise ValueError("That circulation does not belong to this report.")
    return one_circulation(pg, schedule_id, circulation_id)


def one_circulation(pg: Session, schedule_id: int, circulation_id: int) -> dict:
    row = pg.execute(text("""
        SELECT circulation_id, name, subject, body_html, sort_order, enabled,
               created_by, created_at, updated_by, updated_at
          FROM minehub.report_circulation
         WHERE circulation_id = :c AND schedule_id = :s"""),
        {"c": circulation_id, "s": schedule_id}).mappings().first()
    if not row:
        raise ValueError("No such circulation on this report.")
    return dict(row)


def remove_circulation(pg: Session, schedule_id: int, circulation_id: int) -> dict:
    """Delete a circulation. Its recipients go with it, by ON DELETE CASCADE.

    THE LAST ONE CANNOT GO. A report with no circulation has nowhere to put a
    recipient, and the screen would offer an Add button that could not work.
    Switch it off instead -- `enabled` exists for exactly that.
    """
    left = pg.execute(text(
        "SELECT count(*) FROM minehub.report_circulation WHERE schedule_id = :s"),
        {"s": schedule_id}).scalar()
    if left <= 1:
        raise ValueError(
            "This is the only circulation. Switch it off rather than deleting "
            "it — a report with none has nowhere to put a recipient.")
    people = pg.execute(text(
        "SELECT count(*) FROM minehub.report_recipient "
        "WHERE circulation_id = :c AND active"), {"c": circulation_id}).scalar()
    n = pg.execute(text(
        "DELETE FROM minehub.report_circulation "
        "WHERE circulation_id = :c AND schedule_id = :s"),
        {"c": circulation_id, "s": schedule_id}).rowcount
    pg.commit()
    if not n:
        raise ValueError("That circulation does not belong to this report.")
    return {"ok": True, "removed_people": people}


def set_circulation(pg: Session, schedule_id: int, recipient_id: int,
                    circulation_id: int, who: str) -> dict:
    """Move somebody to another circulation -- i.e. onto a different mail."""
    owner = pg.execute(text(
        "SELECT schedule_id FROM minehub.report_circulation "
        "WHERE circulation_id = :c"), {"c": circulation_id}).scalar()
    if owner != schedule_id:
        raise ValueError("That circulation belongs to a different report.")
    n = pg.execute(text("""
        UPDATE minehub.report_recipient SET circulation_id = :c
         WHERE recipient_id = :r AND schedule_id = :s AND active"""),
        {"c": circulation_id, "r": recipient_id, "s": schedule_id}).rowcount
    pg.commit()
    if not n:
        raise ValueError("That recipient is not on the list.")
    return {"recipient_id": recipient_id, "circulation_id": circulation_id}


# ---------------------------------------------------------------------- runs
def runs(pg: Session, schedule_id: int, limit: int = 20) -> list[dict]:
    rows = pg.execute(text("""
        SELECT run_id, run_for, trigger_kind, status, started_at, finished_at,
               bytes, recipients, attempt, error, started_by
          FROM minehub.report_run
         WHERE schedule_id = :s
         ORDER BY started_at DESC
         LIMIT :lim"""), {"s": schedule_id, "lim": limit}).mappings().all()
    return [dict(r) for r in rows]


def window_for(date_window: str, today: date | None = None) -> tuple[date, date]:
    """The dates a scheduled run covers.

    The screen follows whatever filter a person left on it. An unattended run
    cannot, so the rule is stated here and stored on the schedule.

    'mtd_to_last_completed' ends on YESTERDAY, not today: the Executive
    Summary's own server cuts its end back to the last day that has ENDED, and
    a 14:00 run asking for today would be asking for a day still in progress.
    """
    today = today or date.today()
    if date_window == "previous_day":
        d = today - timedelta(days=1)
        return d, d
    end = today - timedelta(days=1)
    return end.replace(day=1), end


def last_status(pg: Session, schedule_id: int) -> dict | None:
    """The most recent run, for the banner at the top of the tab."""
    got = runs(pg, schedule_id, limit=1)
    return got[0] if got else None
