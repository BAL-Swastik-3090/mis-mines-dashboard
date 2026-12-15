"""The roster, the leave, the calendar — and the engine that reads all three.

Everything here answers one question in different shapes: who is working, when,
and on what. The roster says who is expected; leave says who is not; the
calendar says when nobody is; and the allocation engine puts the people who
remain onto the machines that need them.

The engine proposes. Accepting a proposal writes exactly the same deployment
rows a supervisor deploying by hand would write, through the same readiness
check, because a shortcut that skips the check is a shortcut that eventually
puts an unlicensed operator on a dozer.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta

from fastapi import (APIRouter, Body, Depends, File, HTTPException, Query,
                     Request, UploadFile)
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import deployer, readiness, roster

router = APIRouter(prefix="/api/workforce", tags=["Workforce"])

VIEW = "ops.roster.view"
MANAGE = "ops.roster.manage"
APPLY = "ops.leave.apply"
APPROVE = "ops.leave.approve"
DEPLOY = "ops.shift.manage"


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


def _perms(request: Request) -> set:
    return getattr(request.state, "permissions", None) or set()


def _require(request: Request, permission: str, what: str) -> None:
    if permission not in _perms(request):
        raise HTTPException(403, f"You do not have permission to {what}. "
                                 "An Access Manager can add it to your role.")


def _event(db, request: Request, event_type: str, *, party_id=None,
           payload: dict | None = None) -> None:
    db.execute(text("""
        INSERT INTO event (event_type, occurred_at, recorded_at, source,
                           party_id, payload, recorded_by)
        VALUES (:t, now(), now(), 'WEB', :p, CAST(:pl AS jsonb), :by)
    """), {"t": event_type, "p": party_id,
           "pl": json.dumps(payload or {}, default=str), "by": _actor(request)})


def _day(value: str | None) -> date:
    return date.fromisoformat(value) if value else date.today()


def _party_of(db, operator_id: int):
    """The person behind an operator row, so an event hangs off a human.

    `event.party_id` is what ties a change to somebody the rest of the platform
    already knows; the operator id is this module's own handle and means
    nothing to the other screens.
    """
    return db.execute(text("SELECT party_id FROM operator WHERE operator_id = :o"),
                      {"o": operator_id}).scalar()


ROSTER_EVENTS = ("ROSTER_ASSIGNED", "ROSTER_ENDED", "ROSTER_IMPORTED",
                 "ROSTER_DAY_SET", "ROSTER_DAY_CLEARED")


@router.get("/activity")
def roster_activity(request: Request,
                    days: int = Query(30, ge=1, le=365),
                    operator_id: int | None = Query(None),
                    limit: int = Query(200, ge=1, le=1000),
                    db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Every roster change, newest first: who moved, off what, onto what, by whom.

    Read from the event log rather than from the assignment rows. The rows say
    what the roster is now and, with their dates, what it was; they cannot say
    who typed it or when they typed it, and "who put the night crew on A shift
    last Tuesday" is a question about people, not about dates.
    """
    _require(request, VIEW, "see the roster")

    # The roster events are gathered first, in their own step, and only then
    # joined. Casting payload ->> 'operator_id' to bigint alongside the filter
    # would leave the cast applied to every other kind of event in the table if
    # the planner chose to join before filtering — and one asset event whose
    # payload holds a word where this expects a number would fail the whole
    # query. Narrowing first makes that impossible rather than unlikely.
    return [dict(r) for r in db.execute(text("""
        WITH changes AS (
            SELECT e.event_id, e.event_type, e.occurred_at, e.recorded_by,
                   e.party_id, e.payload
              FROM event e
             WHERE e.event_type = ANY(:types)
               AND e.occurred_at > now() - make_interval(days => :days)
        )
        SELECT c.event_id, c.event_type, c.occurred_at, c.recorded_by,
               p.legal_name                      AS person,
               o.operator_ref,
               c.payload ->> 'from_pattern'      AS from_pattern,
               c.payload ->> 'to_pattern'        AS to_pattern,
               c.payload ->> 'effective_from'    AS effective_from,
               c.payload ->> 'batch'             AS batch,
               (c.payload ->> 'batch_size')::int AS batch_size,
               c.payload ->> 'how'               AS how
          FROM changes c
          LEFT JOIN operator o
                 ON o.operator_id = (c.payload ->> 'operator_id')::bigint
          LEFT JOIN party p ON p.party_id = c.party_id
         -- CAST(:oid AS bigint), not :oid. An untyped parameter compared only
         -- against NULL gives Postgres nothing to infer a type from, and the
         -- whole query is rejected before it runs.
         WHERE (CAST(:oid AS bigint) IS NULL
                OR (c.payload ->> 'operator_id')::bigint = CAST(:oid AS bigint))
         ORDER BY c.occurred_at DESC, c.event_id
         LIMIT :lim
    """), {"types": list(ROSTER_EVENTS), "days": days,
           "oid": operator_id, "lim": limit}).mappings()]


# ── patterns ─────────────────────────────────────────────────────────────────
@router.get("/patterns")
def list_patterns(request: Request, db: Session = Depends(get_minehub_db)) -> list[dict]:
    _require(request, VIEW, "see the roster")
    return [dict(r) for r in db.execute(text("""
        SELECT rp.*,
               (SELECT count(*) FROM roster_assignment ra
                 WHERE ra.pattern_id = rp.pattern_id AND ra.effective_to IS NULL) AS people
        FROM roster_pattern rp ORDER BY rp.is_active DESC, rp.code
    """)).mappings()]


@router.post("/patterns")
def create_pattern(request: Request, body: dict = Body(...),
                   db: Session = Depends(get_minehub_db)) -> dict:
    """Define a cycle.

    The slots are validated against the shift codes the mine actually runs: a
    pattern referring to a D shift that does not exist is a roster that silently
    puts nobody anywhere.
    """
    _require(request, MANAGE, "manage the roster")

    slots = [str(s or "REST").upper().strip() for s in (body.get("slots") or [])]
    if not slots:
        raise HTTPException(400, "A pattern needs at least one day in its cycle.")

    known = {r[0].upper() for r in db.execute(
        text("SELECT code FROM shift_calendar")).all()} | {roster.REST}
    unknown = sorted({s for s in slots if s not in known})
    if unknown:
        raise HTTPException(400, f"This mine has no shift called {', '.join(unknown)}. "
                                 f"Known shifts: {', '.join(sorted(known - {roster.REST}))}.")

    row = db.execute(text("""
        INSERT INTO roster_pattern (code, name, description, cycle_days, slots, created_by)
        VALUES (:c, :n, :d, :days, CAST(:slots AS jsonb), :by)
        RETURNING pattern_id, code, name, cycle_days, slots
    """), {"c": (body.get("code") or "").strip().upper(),
           "n": body.get("name") or body.get("code"),
           "d": body.get("description"), "days": len(slots),
           "slots": json.dumps(slots), "by": _actor(request)}).mappings().first()

    _event(db, request, "ROSTER_PATTERN_CREATED",
           payload={"code": row["code"], "cycle_days": row["cycle_days"], "slots": slots})
    db.commit()
    return dict(row)


@router.patch("/patterns/{pattern_id}")
def update_pattern(pattern_id: int, request: Request, body: dict = Body(...),
                   db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, MANAGE, "manage the roster")
    sets, params = [], {"id": pattern_id}
    for field in ("name", "description", "is_active"):
        if field in body:
            sets.append(f"{field} = :{field}")
            params[field] = body[field]
    if "slots" in body:
        slots = [str(s or "REST").upper() for s in body["slots"]]
        sets += ["slots = CAST(:slots AS jsonb)", "cycle_days = :days"]
        params |= {"slots": json.dumps(slots), "days": len(slots)}
    if not sets:
        raise HTTPException(400, "Nothing to change.")
    row = db.execute(text(f"""
        UPDATE roster_pattern SET {', '.join(sets)}, updated_at = now()
        WHERE pattern_id = :id RETURNING *
    """), params).mappings().first()
    if not row:
        raise HTTPException(404, "That pattern no longer exists.")
    db.commit()
    return dict(row)


@router.get("/patterns/suggestions")
def pattern_suggestions(request: Request,
                        db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Cycles this mine could adopt, built from its own shift calendar."""
    _require(request, VIEW, "see the roster")
    return roster.suggested_patterns(db)


@router.post("/patterns/adopt")
def adopt_patterns(request: Request, body: dict = Body(...),
                   db: Session = Depends(get_minehub_db)) -> dict:
    """Create the suggested patterns somebody picked.

    Only ever creates what was named. A suggestion already on file is left
    exactly as it is, because somebody may well have edited it since — an
    adopt that quietly overwrote a mine's own changes would be the last time
    anybody used this button.
    """
    _require(request, MANAGE, "manage the roster")
    wanted = {str(c).upper() for c in (body.get("codes") or [])}
    if not wanted:
        raise HTTPException(400, "Nothing was chosen.")

    created, skipped = [], []
    for suggestion in roster.suggested_patterns(db):
        if suggestion["code"].upper() not in wanted:
            continue
        if suggestion["exists"]:
            skipped.append(suggestion["code"])
            continue
        db.execute(text("""
            INSERT INTO roster_pattern (code, name, description, cycle_days, slots, created_by)
            VALUES (:c, :n, :d, :days, CAST(:slots AS jsonb), :by)
            ON CONFLICT (code) DO NOTHING
        """), {"c": suggestion["code"], "n": suggestion["name"],
               "d": suggestion["description"], "days": suggestion["cycle_days"],
               "slots": json.dumps(suggestion["slots"]), "by": _actor(request)})
        created.append(suggestion["code"])

    _event(db, request, "ROSTER_PATTERNS_ADOPTED",
           payload={"created": created, "already_there": skipped})
    db.commit()
    return {"ok": True, "created": created, "already_there": skipped,
            "message": (f"{len(created)} pattern(s) created."
                        + (f" {len(skipped)} were already defined and were left alone."
                           if skipped else ""))}


# ── who is on which pattern ──────────────────────────────────────────────────
@router.post("/assignments")
def assign_roster(request: Request, body: dict = Body(...),
                  db: Session = Depends(get_minehub_db)) -> dict:
    """Put people on a pattern, from a date.

    Takes a list, because rostering happens a crew at a time and doing it one
    person at a time is thirty clicks for something that is one decision.

    An existing open assignment is closed the day before this one starts rather
    than deleted: the roster has to be able to explain last month.
    """
    _require(request, MANAGE, "manage the roster")

    operator_ids = body.get("operator_ids") or ([body["operator_id"]]
                                                if body.get("operator_id") else [])
    if not operator_ids:
        raise HTTPException(400, "Nobody was selected.")
    pattern_id = body.get("pattern_id")
    if not pattern_id:
        raise HTTPException(400, "Choose a pattern.")

    effective_from = _day(body.get("effective_from"))
    anchor = _day(body.get("anchor_date") or body.get("effective_from"))

    # Read what each of them is on before any of it is changed. Afterwards the
    # old pattern is only recoverable by reading closed rows and reasoning about
    # dates, and "which shift did Ajaya move off, and when" is the question this
    # screen exists to answer.
    was_on = {r["operator_id"]: r for r in db.execute(text("""
        SELECT ra.operator_id, ra.pattern_id, rp.code AS pattern_code,
               ra.effective_from
          FROM roster_assignment ra
          JOIN roster_pattern rp ON rp.pattern_id = ra.pattern_id
         WHERE ra.operator_id = ANY(:ids) AND ra.effective_to IS NULL
    """), {"ids": operator_ids}).mappings()}

    db.execute(text("""
        UPDATE roster_assignment SET effective_to = :yesterday
        WHERE operator_id = ANY(:ids) AND effective_to IS NULL
          AND effective_from <= :yesterday
    """), {"ids": operator_ids, "yesterday": effective_from - timedelta(days=1)})

    # An assignment that never took effect is replaced outright rather than
    # closed with a backwards date the constraint would refuse.
    db.execute(text("""
        DELETE FROM roster_assignment
        WHERE operator_id = ANY(:ids) AND effective_to IS NULL
          AND effective_from >= :from
    """), {"ids": operator_ids, "from": effective_from})

    db.execute(text("""
        INSERT INTO roster_assignment (operator_id, pattern_id, anchor_date,
                                       effective_from, plant_id, remarks, created_by)
        SELECT unnest(CAST(:ids AS bigint[])), :p, :anchor, :from, :plant, :r, :by
    """), {"ids": operator_ids, "p": pattern_id, "anchor": anchor,
           "from": effective_from, "plant": body.get("plant_id"),
           "r": body.get("remarks"), "by": _actor(request)})

    # One event per person, not one per click.
    #
    # The summary this used to write said "operators: 5" — enough to know
    # something happened, useless for the only questions anybody asks of a
    # roster afterwards: who moved, off what, onto what, from when. A bulk
    # change is still one decision, so the events carry a shared batch id and
    # the screen groups them back together.
    moved_to = db.execute(text(
        "SELECT code FROM roster_pattern WHERE pattern_id = :p"),
        {"p": pattern_id}).scalar()
    batch = str(uuid.uuid4())
    for oid in operator_ids:
        before = was_on.get(oid)
        _event(db, request, "ROSTER_ASSIGNED",
               party_id=_party_of(db, oid),
               payload={"operator_id": oid,
                        "from_pattern_id": before["pattern_id"] if before else None,
                        "from_pattern": before["pattern_code"] if before else None,
                        "to_pattern_id": pattern_id,
                        "to_pattern": moved_to,
                        "effective_from": effective_from.isoformat(),
                        "batch": batch,
                        "batch_size": len(operator_ids),
                        "how": body.get("how") or "SCREEN"})
    db.commit()
    return {"ok": True, "assigned": len(operator_ids),
            "effective_from": effective_from.isoformat()}


@router.delete("/assignments/{operator_id}")
def end_roster(operator_id: int, request: Request,
               on: str | None = Query(None),
               db: Session = Depends(get_minehub_db)) -> dict:
    """Take somebody off the roster from a date, without erasing that they were on it."""
    _require(request, MANAGE, "manage the roster")
    until = _day(on)
    before = db.execute(text("""
        SELECT ra.pattern_id, rp.code
          FROM roster_assignment ra
          JOIN roster_pattern rp ON rp.pattern_id = ra.pattern_id
         WHERE ra.operator_id = :o AND ra.effective_to IS NULL
    """), {"o": operator_id}).mappings().first()
    db.execute(text("""
        UPDATE roster_assignment SET effective_to = :until
        WHERE operator_id = :o AND effective_to IS NULL
    """), {"o": operator_id, "until": until})
    _event(db, request, "ROSTER_ENDED", party_id=_party_of(db, operator_id),
           payload={"operator_id": operator_id,
                    "from_pattern_id": before["pattern_id"] if before else None,
                    "from_pattern": before["code"] if before else None,
                    "to_pattern": None,
                    "effective_from": until.isoformat(),
                    "effective_to": until.isoformat()})
    db.commit()
    return {"ok": True}


# ── single days, set by hand ─────────────────────────────────────────────────
@router.put("/days")
def set_days(request: Request, body: dict = Body(...),
             db: Session = Depends(get_minehub_db)) -> dict:
    """Set what particular people work on particular days.

    Takes a list of cells, because this is the screen where somebody drags
    across a fortnight of one crew and says "these are all C". Doing that a
    request at a time is eighty round trips for one decision.

    `shift` is a shift code, or null for a rest day given on purpose. This does
    not touch anybody's pattern: the pattern still says what they normally work
    and these days say what they are doing instead.
    """
    _require(request, MANAGE, "manage the roster")

    cells = body.get("cells") or []
    if not cells:
        operator_ids = body.get("operator_ids") or []
        dates = body.get("dates") or []
        if not operator_ids or not dates:
            raise HTTPException(400, "Nothing was selected.")
        cells = [{"operator_id": o, "date": d} for o in operator_ids for d in dates]

    shift = body.get("shift")
    shift = str(shift).strip().upper() if shift else None
    reason = (body.get("reason") or "").strip() or None
    actor = _actor(request)

    if shift:
        known = {r[0].upper() for r in db.execute(
            text("SELECT code FROM shift_calendar")).all()}
        if shift not in known:
            raise HTTPException(400,
                f"This mine has no shift called {shift}. "
                f"It runs: {', '.join(sorted(known))}.")

    # What each of those days said before, so the history can report a change
    # rather than only an assertion. Read in one query, not one per cell.
    pairs = [(int(c["operator_id"]), _day(c["date"])) for c in cells]
    before = {(r["operator_id"], r["on_date"]): r["shift_code"]
              for r in db.execute(text("""
        SELECT operator_id, on_date, shift_code FROM roster_day
         WHERE (operator_id, on_date) IN (
               SELECT unnest(CAST(:ops AS bigint[])), unnest(CAST(:days AS date[])))
    """), {"ops": [o for o, _ in pairs],
           "days": [d for _, d in pairs]}).mappings()}

    for operator_id, on_date in pairs:
        db.execute(text("""
            INSERT INTO roster_day (operator_id, on_date, shift_code, reason,
                                    created_by, updated_by)
            VALUES (:o, :d, :s, :r, :by, :by)
            ON CONFLICT (operator_id, on_date) DO UPDATE
               SET shift_code = EXCLUDED.shift_code,
                   reason     = EXCLUDED.reason,
                   updated_by = EXCLUDED.updated_by
        """), {"o": operator_id, "d": on_date, "s": shift, "r": reason, "by": actor})

    batch = str(uuid.uuid4())
    for operator_id, on_date in pairs:
        was = before.get((operator_id, on_date))
        _event(db, request, "ROSTER_DAY_SET", party_id=_party_of(db, operator_id),
               payload={"operator_id": operator_id,
                        "from_pattern": was or None,
                        "to_pattern": shift or "rest",
                        "effective_from": on_date.isoformat(),
                        "batch": batch, "batch_size": len(pairs),
                        "how": "CELL", "reason": reason})
    db.commit()
    return {"ok": True, "days_set": len(pairs),
            "shift": shift or "rest day"}


@router.delete("/days")
def clear_days(request: Request, body: dict = Body(...),
               db: Session = Depends(get_minehub_db)) -> dict:
    """Give those days back to the pattern.

    Not the same as setting a rest day. A rest day is a decision and stays on
    the record; this removes the decision, and the day goes back to being
    whatever the person's pattern says — or to nothing, if they have no pattern.
    """
    _require(request, MANAGE, "manage the roster")

    cells = body.get("cells") or []
    if not cells:
        raise HTTPException(400, "Nothing was selected.")
    pairs = [(int(c["operator_id"]), _day(c["date"])) for c in cells]

    removed = db.execute(text("""
        DELETE FROM roster_day
         WHERE (operator_id, on_date) IN (
               SELECT unnest(CAST(:ops AS bigint[])), unnest(CAST(:days AS date[])))
        RETURNING operator_id, on_date, shift_code
    """), {"ops": [o for o, _ in pairs],
           "days": [d for _, d in pairs]}).mappings().all()

    batch = str(uuid.uuid4())
    for r in removed:
        _event(db, request, "ROSTER_DAY_CLEARED",
               party_id=_party_of(db, r["operator_id"]),
               payload={"operator_id": r["operator_id"],
                        "from_pattern": r["shift_code"] or "rest",
                        "to_pattern": None,
                        "effective_from": r["on_date"].isoformat(),
                        "batch": batch, "batch_size": len(removed),
                        "how": "CELL"})
    db.commit()
    return {"ok": True, "days_cleared": len(removed)}


@router.get("/shifts")
def shifts_the_mine_runs(request: Request,
                         db: Session = Depends(get_minehub_db)) -> list[dict]:
    """The shifts a day may be set to, with their hours.

    The picker is built from this rather than from a list in the browser, so a
    shift the mine stops running stops being offered without a release.
    """
    _require(request, VIEW, "see the roster")
    return [dict(r) for r in db.execute(text("""
        SELECT DISTINCT ON (code)
               code, name, start_time, end_time, planned_hours, crosses_midnight
          FROM shift_calendar
         WHERE valid_to IS NULL OR valid_to >= CURRENT_DATE
         ORDER BY code, valid_from DESC
    """)).mappings()]


@router.get("/comp-off")
def comp_off(request: Request,
             from_date: str | None = Query(None),
             to_date: str | None = Query(None),
             db: Session = Depends(get_minehub_db)) -> dict:
    """Who has worked a holiday, and therefore is owed a day back.

    Earned, not granted. A comp off exists because somebody was on shift on a
    day the company declared a holiday, and that fact is already in the roster
    — the day they worked and the holiday it fell on. Asking a supervisor to
    remember and record it separately is asking for a debt the mine forgets and
    the man does not.

    Derived rather than stored for the same reason every other figure here is:
    a stored count drifts from the roster the first time a day is changed, and
    then two screens disagree about what somebody is owed.
    """
    _require(request, VIEW, "see the roster")

    start = _day(from_date) if from_date else date(date.today().year, 1, 1)
    end = _day(to_date) if to_date else date(date.today().year, 12, 31)

    rows = [dict(r) for r in db.execute(text("""
        SELECT o.operator_id, o.operator_ref, p.legal_name AS person,
               t.name AS trade, h.holiday_date, h.name AS holiday,
               COALESCE(rd.shift_code, rp.code) AS worked_as,
               (rd.operator_id IS NOT NULL) AS set_by_hand
          FROM holiday h
          JOIN operator o ON o.profile_status = 'ACTIVE'
          JOIN party p ON p.party_id = o.party_id
          LEFT JOIN trade t ON t.trade_id = o.trade_id
          -- Set by hand on the day itself.
          LEFT JOIN roster_day rd
                 ON rd.operator_id = o.operator_id
                AND rd.on_date = h.holiday_date
                AND rd.shift_code IS NOT NULL
          -- Or put there by the pattern they are on.
          LEFT JOIN roster_assignment ra
                 ON ra.operator_id = o.operator_id
                AND ra.effective_from <= h.holiday_date
                AND (ra.effective_to IS NULL OR ra.effective_to >= h.holiday_date)
          LEFT JOIN roster_pattern rp ON rp.pattern_id = ra.pattern_id
         WHERE h.holiday_date BETWEEN :f AND :t
           -- Working it is the whole test. A pattern that rests them on the
           -- holiday owes nothing, and neither does a day nobody set.
           AND (rd.shift_code IS NOT NULL
                OR (rp.pattern_id IS NOT NULL
                    AND upper(COALESCE(rp.slots ->> (
                          ((h.holiday_date - ra.anchor_date) % rp.cycle_days)
                        ), 'REST')) <> 'REST'))
         ORDER BY p.legal_name, h.holiday_date
    """), {"f": start, "t": end}).mappings()]

    by_person: dict[int, dict] = {}
    for r in rows:
        who = by_person.setdefault(r["operator_id"], {
            "operator_id": r["operator_id"], "operator_ref": r["operator_ref"],
            "person": r["person"], "trade": r["trade"], "earned": 0, "days": []})
        who["earned"] += 1
        who["days"].append({"date": r["holiday_date"].isoformat(),
                            "holiday": r["holiday"], "shift": r["worked_as"],
                            "by_hand": r["set_by_hand"]})

    people = sorted(by_person.values(), key=lambda x: -x["earned"])
    return {"from": start.isoformat(), "to": end.isoformat(),
            "people": people,
            "owed_in_total": sum(x["earned"] for x in people)}


@router.put("/cover/{asset_id}/crew")
def set_crew(asset_id: int, request: Request, body: dict = Body(...),
             db: Session = Depends(get_minehub_db)) -> dict:
    """Name everybody who runs this machine. A plan, not a deployment.

    A tipper is not run by one man. It has a driver on each shift and somebody
    who covers when one of them is off, and the register has always been able
    to say so — operator_assignment has no unique key on the machine, and never
    did. The screen was the thing insisting on one name.

    Nothing here puts anybody on a machine today. This is the standing map of
    who runs what, which is what a shift is built from; deploying is a separate
    act on a separate day, and conflating the two would mean editing a plan
    silently sent somebody out.

    The whole crew is sent, not a change to it. A caller that adds and removes
    one at a time has to know what is already there and gets it wrong the first
    time two people edit at once; sending the list means the last writer's
    intention is what stands, and it is legible in one row of the audit.
    """
    _require(request, MANAGE, "manage the roster")

    # Either a plain list of ids, or a list saying what each person is on this
    # machine. The role column has carried a default of PRIMARY since it was
    # written, which is the mine's own answer to "several people, one machine":
    # one drives it, the others cover.
    raw = body.get("operators") or body.get("operator_ids") or []
    shift = (body.get("shift") or "").strip().upper() or None

    # Role AND shift, per person. A tipper from the mine's alert list has a
    # different driver on A, B and C, so the shift belongs to the person on the
    # machine rather than to the request -- which is what it used to be, one
    # value applied to everybody added in that call.
    wanted: dict[int, dict] = {}
    for item in raw:
        if isinstance(item, dict):
            wanted[int(item["operator_id"])] = {
                "role": str(item.get("role") or "PRIMARY").strip().upper() or "PRIMARY",
                # Absent means "unchanged" for somebody already on the crew and
                # "the request's shift" for somebody being added, so a caller
                # that knows nothing about shifts cannot wipe one by omission.
                "shift": (str(item["shift"]).strip().upper() or None)
                         if item.get("shift") not in (None, "") else
                         (None if "shift" in item else "__keep__"),
            }
        else:
            wanted[int(item)] = {"role": "PRIMARY", "shift": "__keep__"}

    machine = db.execute(text(
        "SELECT asset_id, fleet_code FROM asset WHERE asset_id = :a"),
        {"a": asset_id}).mappings().first()
    if not machine:
        raise HTTPException(404, "No such machine.")

    current = {r["operator_id"]: dict(r) for r in db.execute(text("""
        SELECT operator_id, operator_assignment_id, role, shift
          FROM operator_assignment
         WHERE asset_id = :a AND status = 'ACTIVE'
    """), {"a": asset_id}).mappings()}

    actor = _actor(request)
    added = sorted(set(wanted) - set(current))
    removed = sorted(set(current) - set(wanted))

    if removed:
        # Ended, not deleted. Who ran this machine in March is a question the
        # register has to answer after somebody has come off it.
        db.execute(text("""
            UPDATE operator_assignment
               SET status = 'ENDED', valid_to = CURRENT_DATE
             WHERE asset_id = :a AND status = 'ACTIVE'
               AND operator_id = ANY(:ids)
        """), {"a": asset_id, "ids": removed})

    for operator_id in added:
        want = wanted[operator_id]
        db.execute(text("""
            INSERT INTO operator_assignment
                   (operator_id, asset_id, shift, role, valid_from,
                    status, assigned_by, created_by)
            VALUES (:o, :a, :s, :r, CURRENT_DATE, 'ACTIVE', :by, :by)
        """), {"o": operator_id, "a": asset_id,
               "s": shift if want["shift"] == "__keep__" else want["shift"],
               # Never NULL. Passing one explicitly overrides the column's own
               # default, which is how this failed the first time it ran.
               "r": want["role"] or "PRIMARY", "by": actor})

    # ── CHANGING WHAT SOMEBODY IS, NOT ONLY WHETHER THEY ARE ON IT ──────────
    #
    # This used to insert the added and end the removed, and nothing else. So
    # moving a man from relief to primary -- the most ordinary edit this screen
    # has -- was accepted by the form, sent by the browser, and silently
    # dropped here, because he was on the crew before and after. The screen
    # looked right until it was reloaded.
    changed = []
    for operator_id, want in wanted.items():
        was = current.get(operator_id)
        if not was:
            continue
        role_new = want["role"] or "PRIMARY"
        shift_new = was["shift"] if want["shift"] == "__keep__" else want["shift"]
        if role_new == (was["role"] or "") and shift_new == was["shift"]:
            continue
        db.execute(text("""
            UPDATE operator_assignment
               SET role = :r, shift = :s
             WHERE operator_assignment_id = :id
        """), {"r": role_new, "s": shift_new, "id": was["operator_assignment_id"]})
        changed.append({"operator_id": operator_id,
                        "from": {"role": was["role"], "shift": was["shift"]},
                        "to": {"role": role_new, "shift": shift_new}})

    if added or removed or changed:
        _event(db, request, "MACHINE_CREW_SET",
               payload={"asset_id": asset_id, "fleet_code": machine["fleet_code"],
                        "added": added, "removed": removed, "changed": changed,
                        "crew_size": len(wanted), "shift": shift})
    db.commit()

    return {"ok": True, "asset_id": asset_id, "fleet_code": machine["fleet_code"],
            "crew_size": len(wanted), "added": len(added), "removed": len(removed),
            "changed": len(changed)}


@router.get("/cover/export")
def export_crews(request: Request,
                 db: Session = Depends(get_minehub_db)):
    """The whole plan as a workbook: one row per person per machine.

    One row per person, not one per machine with the names in a cell. A cell
    holding "A, B, C" is a cell somebody edits into "A,B , C" and an import
    that has to guess what they meant. A row per pairing is the shape the
    register already has, and it is the shape that comes back cleanly.
    """
    _require(request, VIEW, "see the roster")
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    rows = [dict(r) for r in db.execute(text("""
        SELECT a.fleet_code, a.registration_no, t.name AS asset_type,
               t.category, ou.name AS department,
               o.operator_ref, p.legal_name AS person, oa.role, oa.shift,
               (SELECT i.external_code FROM party_identity i
                 WHERE i.party_id = p.party_id AND i.system = 'CONTRACTOR'
                 ORDER BY i.party_identity_id LIMIT 1) AS employee_id
          FROM asset a
          JOIN asset_type t ON t.asset_type_id = a.asset_type_id
          LEFT JOIN org_unit ou ON ou.org_unit_id = a.org_unit_id
          LEFT JOIN operator_assignment oa
                 ON oa.asset_id = a.asset_id AND oa.status = 'ACTIVE'
          -- Same rule as the screen this exports: off the rolls is not crew.
          LEFT JOIN operator o ON o.operator_id = oa.operator_id
                              AND o.profile_status = 'ACTIVE' 
          LEFT JOIN party p ON p.party_id = o.party_id
         WHERE a.status IN (SELECT code FROM asset_stage WHERE in_fleet)
         ORDER BY t.name, a.fleet_code, oa.role, p.legal_name
    """)).mappings()]

    wb = Workbook()
    head = Font(bold=True, color="FFFFFF", size=10)
    navy = PatternFill("solid", fgColor="16233C")

    sheet = wb.active
    sheet.title = "Crews"
    sheet.append(["Machine", "Registration", "Type", "Category", "Department",
                  "Employee ID", "Operator reference", "Person", "Role", "Shift"])
    for cell in sheet[1]:
        cell.font = head
        cell.fill = navy

    for r in rows:
        sheet.append([r["fleet_code"], r["registration_no"], r["asset_type"],
                      r["category"], r["department"], r["employee_id"],
                      r["operator_ref"], r["person"], r["role"], r["shift"]])

    for col, width in zip("ABCDEFGHIJ", (18, 16, 18, 14, 22, 13, 20, 26, 12, 10)):
        sheet.column_dimensions[col].width = width
    sheet.freeze_panes = "A2"

    key = wb.create_sheet("Key")
    key.append(["This file", ""])
    key.append(["Crews", "One row per person per machine. A machine with three "
                         "people has three rows; one with nobody has a row with "
                         "the person columns empty."])
    key.append(["", "Rows are matched on the operator reference and the machine's "
                    "fleet code, never on the names."])
    key.append(["", "Add a row to put somebody on a machine. Delete a row and "
                    "nothing happens — taking somebody off is done by clearing "
                    "the Person column, so a row deleted by accident cannot "
                    "quietly empty a crew."])
    key.append(["Role", "PRIMARY for the person who normally runs it, RELIEF for "
                        "cover, STANDBY, TRAINEE."])
    for col, width in zip("AB", (16, 90)):
        key.column_dimensions[col].width = width

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    name = f"Kaliapani-crews-{date.today().isoformat()}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.post("/cover/import")
async def import_crews(request: Request, file: UploadFile = File(...),
                       dry_run: bool = Query(True),
                       db: Session = Depends(get_minehub_db)) -> dict:
    """Read a Crews sheet back. A dry run by default, like every other import.

    Rows are matched on the fleet code and the operator reference, never on the
    names. Two people called Sahoo is not a hypothetical at a mine this size,
    and neither is two machines somebody has typed the same nickname against.
    """
    _require(request, MANAGE, "manage the roster")
    from io import BytesIO

    from openpyxl import load_workbook

    raw = await file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(400, "That file is larger than 10 MB.")
    try:
        wb = load_workbook(BytesIO(raw), data_only=True)
    except Exception:                                   # noqa: BLE001
        raise HTTPException(400, "That does not open as an Excel workbook.")

    sheet = wb["Crews"] if "Crews" in wb.sheetnames else wb.active

    machines = {str(r[0]).strip().upper(): r[1] for r in db.execute(text(
        "SELECT fleet_code, asset_id FROM asset WHERE fleet_code IS NOT NULL")).all()}
    people = {str(r[0]).strip().upper(): (r[1], r[2]) for r in db.execute(text("""
        SELECT o.operator_ref, o.operator_id, p.legal_name
          FROM operator o JOIN party p ON p.party_id = o.party_id
         WHERE o.operator_ref IS NOT NULL AND o.profile_status = 'ACTIVE'
    """)).all()}
    current = {(r[0], r[1]) for r in db.execute(text(
        "SELECT asset_id, operator_id FROM operator_assignment "
        "WHERE status = 'ACTIVE'")).all()}

    # Column positions from the header, not assumed: a file that has been round
    # the office has had columns moved.
    where = {}
    for col in range(1, sheet.max_column + 1):
        label = str(sheet.cell(row=1, column=col).value or "").strip().lower()
        if label:
            where[label] = col

    for needed in ("machine", "operator reference"):
        if needed not in where:
            raise HTTPException(400,
                f"This sheet has no {needed.title()} column, so its rows cannot "
                "be matched. Export the plan again and edit that file.")

    wanted: dict[int, dict[int, str]] = {}
    changes, problems = [], []
    for n in range(2, sheet.max_row + 1):
        fleet = str(sheet.cell(row=n, column=where["machine"]).value or "").strip().upper()
        ref = str(sheet.cell(row=n, column=where["operator reference"]).value or "").strip().upper()
        if not fleet:
            continue
        asset_id = machines.get(fleet)
        if not asset_id:
            problems.append({"row": n, "ref": fleet,
                             "why": "No machine has that fleet code."})
            continue
        wanted.setdefault(asset_id, {})
        if not ref:
            continue                      # a machine listed with nobody on it
        person = people.get(ref)
        if not person:
            problems.append({"row": n, "ref": ref,
                             "why": "No active operator has that reference."})
            continue
        role = str(sheet.cell(row=n, column=where.get("role", 0)).value
                   or "PRIMARY").strip().upper() if where.get("role") else "PRIMARY"
        wanted[asset_id][person[0]] = role or "PRIMARY"
        if (asset_id, person[0]) not in current:
            changes.append({"row": n, "ref": ref, "display_name": person[1],
                            "fleet_code": fleet, "role": role, "action": "add"})

    for asset_id, crew in wanted.items():
        for a, o in current:
            if a == asset_id and o not in crew:
                changes.append({"row": 0, "ref": "", "fleet_code": "",
                                "display_name": "", "action": "remove",
                                "asset_id": a, "operator_id": o})

    if not dry_run:
        for asset_id, crew in wanted.items():
            set_crew(asset_id, request, body={"operators": [
                {"operator_id": o, "role": r} for o, r in crew.items()]}, db=db)

    return {"dry_run": dry_run, "file": file.filename, "sheet": sheet.title,
            "machines_in_file": len(wanted),
            "changes": changes, "problems": problems,
            "summary": {"would_change" if dry_run else "changed": len(changes),
                        "rejected": len(problems)}}


@router.get("/cover")
def who_can_run(request: Request,
                day: str | None = Query(None),
                asset_id: int | None = Query(None),
                asset_type_id: int | None = Query(None),
                only_gaps: bool = Query(False),
                db: Session = Depends(get_minehub_db)) -> dict:
    """For each machine: who normally runs it, and who else could today.

    The question this answers is asked at six in the morning when somebody has
    not turned up, and it is asked about a particular machine: the tipper is in
    the yard, its driver is on leave, who else is cleared to take it out. Until
    now that meant opening operators one at a time and reading their
    assessments, which is why it was done from memory instead.

    Competency is read two ways, because the register records it two ways. Most
    of it is by class — cleared on Tippers, which is every tipper. Some of it is
    against one machine, because a mine does sometimes clear a man on one
    particular excavator and not its sister. Both count, and a man cleared on
    the machine itself is offered before one cleared only on its class.

    Availability comes from the roster, so somebody on leave or resting is
    listed and marked rather than hidden. Who is free is a different question
    from who is able, and a supervisor short of a driver wants to see both — the
    man who is able but resting is a phone call, and the man who is not able is
    not.
    """
    _require(request, VIEW, "see the roster")
    on = _day(day)

    machines = [dict(r) for r in db.execute(text("""
        SELECT a.asset_id, a.fleet_code, a.registration_no, a.nickname,
               a.asset_type_id, t.name AS asset_type, t.category, a.status,
               a.ownership, ou.name AS department, own.display_name AS owner,
               -- The whole crew, not the first of them. A machine with three
               -- drivers reported one and the other two were invisible, which
               -- is what made this look like a one-name field.
               COALESCE((
                 SELECT json_agg(json_build_object(
                          'operator_id', oa.operator_id,
                          'person', cp.legal_name,
                          'operator_ref', co.operator_ref,
                          'shift', oa.shift,
                          'role', oa.role,
                          'since', oa.valid_from,
                          -- The assessment for this machine, or for its class.
                          -- A crew chip that cannot say what the man is rated
                          -- is a chip that looks the same for somebody signed
                          -- off at level 4 and somebody never assessed.
                          'level', (SELECT oc.level FROM operator_competency oc
                                     WHERE oc.operator_id = oa.operator_id
                                       AND oc.dimension = 'OVERALL'
                                       AND oc.status = 'ACTIVE'
                                       AND (oc.asset_id = a.asset_id
                                            OR (oc.asset_id IS NULL
                                                AND oc.asset_type_id = a.asset_type_id))
                                     ORDER BY oc.asset_id NULLS LAST LIMIT 1),
                          'rating', (SELECT oc.rating FROM operator_competency oc
                                      WHERE oc.operator_id = oa.operator_id
                                        AND oc.dimension = 'OVERALL'
                                        AND oc.status = 'ACTIVE'
                                        AND (oc.asset_id = a.asset_id
                                             OR (oc.asset_id IS NULL
                                                 AND oc.asset_type_id = a.asset_type_id))
                                      ORDER BY oc.asset_id NULLS LAST LIMIT 1))
                        ORDER BY cp.legal_name)
                   FROM operator_assignment oa
                   JOIN operator co ON co.operator_id = oa.operator_id
                   JOIN party cp ON cp.party_id = co.party_id
                  WHERE oa.asset_id = a.asset_id
                    AND oa.status = 'ACTIVE'
                    -- Somebody off the rolls is not crew, whatever the
                    -- assignment still says. An assignment left open when a
                    -- man retires would otherwise keep him on the machine,
                    -- and a plan is read as a statement of who will drive it.
                    AND co.profile_status = 'ACTIVE'
                    AND oa.valid_from <= :on
                    AND (oa.valid_to IS NULL OR oa.valid_to >= :on)
               ), '[]'::json) AS crew
          FROM asset a
          JOIN asset_type t ON t.asset_type_id = a.asset_type_id
          LEFT JOIN org_unit ou ON ou.org_unit_id = a.org_unit_id
          LEFT JOIN party own ON own.party_id = a.owner_party_id
         -- CANNIBALISED belongs here with the other two: a machine stripped
         -- for parts cannot be run, and offering drivers for it is offering
         -- cover for work that cannot happen.
         WHERE a.status IN (SELECT code FROM asset_stage WHERE in_fleet)
           AND (CAST(:aid AS bigint) IS NULL OR a.asset_id = CAST(:aid AS bigint))
           AND (CAST(:atid AS bigint) IS NULL
                OR a.asset_type_id = CAST(:atid AS bigint))
         ORDER BY t.name, a.fleet_code
    """), {"on": on, "aid": asset_id, "atid": asset_type_id}).mappings()]

    # Everybody cleared on anything, in one query rather than one per machine.
    # A mine with a hundred machines and two hundred people is twenty thousand
    # questions asked that way.
    cleared: dict[tuple, list[dict]] = {}
    for r in db.execute(text("""
        SELECT oc.operator_id, oc.asset_type_id, oc.asset_id, oc.level,
               oc.valid_upto, oc.next_assessment_due, oc.rating,
               p.legal_name AS person, o.operator_ref, t.name AS trade
          FROM operator_competency oc
          JOIN operator o ON o.operator_id = oc.operator_id
                         AND o.profile_status = 'ACTIVE'
          JOIN party p ON p.party_id = o.party_id
          LEFT JOIN trade t ON t.trade_id = o.trade_id
         WHERE oc.dimension = 'OVERALL' AND oc.status = 'ACTIVE'
           AND COALESCE(oc.level, 0) > 0
    """)).mappings():
        key = ("ASSET", r["asset_id"]) if r["asset_id"] else ("TYPE", r["asset_type_id"])
        cleared.setdefault(key, []).append(dict(r))

    everyone = {o for group in cleared.values() for o in (x["operator_id"] for x in group)}
    # The crew too. Somebody assigned to a machine but not cleared on it is
    # exactly the case worth seeing, and leaving them out of the roster read
    # would have shown them with no state at all.
    everyone |= {c["operator_id"] for m in machines for c in (m.get("crew") or [])}
    duty = roster.duty(db, on, on, list(everyone)) if everyone else {}
    iso = on.isoformat()

    # Already on a machine that day, so offering them again would double-book.
    busy = {r[0]: r[1] for r in db.execute(text("""
        SELECT d.operator_id, a.fleet_code
          FROM deployment d
          JOIN shift_instance si ON si.shift_instance_id = d.shift_instance_id
          JOIN asset a ON a.asset_id = d.asset_id
         WHERE si.production_day = :on AND d.ended_at IS NULL
    """), {"on": on}).all()}

    out = []
    for m in machines:
        people = ([dict(x, matched="this machine")
                   for x in cleared.get(("ASSET", m["asset_id"]), [])]
                  + [dict(x, matched="its class")
                     for x in cleared.get(("TYPE", m["asset_type_id"]), [])])

        seen, candidates = set(), []
        for c in people:
            if c["operator_id"] in seen:
                continue          # cleared on the machine beats cleared on its class
            seen.add(c["operator_id"])

            cell = (duty.get(c["operator_id"]) or {}).get(iso) or {}
            state = cell.get("state")
            candidates.append({
                "operator_id": c["operator_id"], "person": c["person"],
                "operator_ref": c["operator_ref"], "trade": c["trade"],
                "level": c["level"], "rating": c["rating"],
                "matched": c["matched"],
                "lapsed": bool(c["valid_upto"] and c["valid_upto"] < on),
                "reassessment_overdue": bool(c["next_assessment_due"]
                                             and c["next_assessment_due"] < on),
                "state": state, "shift": cell.get("shift"),
                "why_not": ("on leave" if state == "LEAVE"
                            else f"already on {busy[c['operator_id']]}"
                            if c["operator_id"] in busy
                            else "resting" if state == "REST"
                            else "not on a roster" if state is None
                            else None),
            })

        # On shift first, then resting, then everybody else: that is the order a
        # supervisor rings round in.
        rank = {"ON": 0, "HOLIDAY": 1, "REST": 2, None: 3, "LEAVE": 4}
        candidates.sort(key=lambda c: (c["operator_id"] in busy,
                                       rank.get(c["state"], 3),
                                       c["matched"] != "this machine",
                                       -(c["level"] or 0)))

        free = [c for c in candidates if not c["why_not"]]
        # What each of the crew is doing that day, so the plan can be read
        # against the roster without opening anybody.
        crew = [dict(c, **{
            "state": ((duty.get(c["operator_id"]) or {}).get(iso) or {}).get("state"),
            "cleared": any(x["operator_id"] == c["operator_id"] for x in candidates),
        }) for c in (m.get("crew") or [])]

        out.append({**m, "crew": crew,
                    "crew_size": len(crew),
                    "crew_not_cleared": sum(1 for c in crew if not c["cleared"]),
                    "can_run": len(candidates),
                    "free_now": len(free),
                    "candidates": candidates})

    if only_gaps:
        out = [m for m in out if m["free_now"] == 0]

    return {"day": iso, "machines": out,
            "machines_with_nobody": sum(1 for m in out if m["can_run"] == 0),
            "machines_with_nobody_free": sum(1 for m in out if m["free_now"] == 0)}


# ── the board ────────────────────────────────────────────────────────────────
@router.get("/board")
def roster_board(request: Request,
                 from_date: str | None = Query(None),
                 to_date: str | None = Query(None),
                 plant_id: int | None = Query(None),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """The calendar grid: everybody, every day in the window.

    Capped at ninety-two days. A year-wide grid is not a screen anybody reads,
    and it is a query that makes the tunnel look broken.
    """
    _require(request, VIEW, "see the roster")
    start = _day(from_date)
    end = _day(to_date) if to_date else start + timedelta(days=30)
    if end < start:
        raise HTTPException(400, "The end of the window is before its start.")
    if (end - start).days > 92:
        raise HTTPException(400, "Ask for at most three months at a time.")

    people = [dict(r) for r in db.execute(text("""
        SELECT o.operator_id, o.operator_ref, o.designation, p.display_name,
               o.org_unit_id, ou.name AS department,
               -- Who they work for and what they do. The board is where a
               -- planner rosters a crew, and a crew is picked out by
               -- contractor and trade far more often than by name.
               e.display_name AS employer, t.name AS trade, t.trade_group,
               ra.pattern_id, rp.code AS pattern_code, rp.name AS pattern_name
        FROM operator o
        JOIN party p ON p.party_id = o.party_id
        LEFT JOIN org_unit ou ON ou.org_unit_id = o.org_unit_id
        LEFT JOIN party e     ON e.party_id = o.employer_party_id
        LEFT JOIN trade t     ON t.trade_id = o.trade_id
        LEFT JOIN roster_assignment ra
               ON ra.operator_id = o.operator_id AND ra.effective_to IS NULL
        LEFT JOIN roster_pattern rp ON rp.pattern_id = ra.pattern_id
        WHERE o.profile_status = 'ACTIVE'
        ORDER BY rp.code NULLS LAST, p.display_name
    """)).mappings()]

    ids = [p["operator_id"] for p in people]
    board = roster.duty(db, start, end, ids, plant_id)
    hols = roster.holidays(db, start, end, plant_id)

    return {
        "from": start.isoformat(), "to": end.isoformat(),
        "people": [{**p, "days": board.get(p["operator_id"], {})} for p in people],
        "holidays": {d.isoformat(): {k: v for k, v in h.items() if k != "holiday_date"}
                     for d, h in hols.items()},
        "shifts": [dict(r) for r in db.execute(text("""
            SELECT code, name, start_time::text, end_time::text
            FROM shift_calendar WHERE valid_to IS NULL OR valid_to >= CURRENT_DATE
            ORDER BY start_time
        """)).mappings()],
    }


@router.get("/coverage")
def day_coverage(request: Request, day: str | None = Query(None),
                 plant_id: int | None = Query(None),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """What one day looks like before anybody turns up."""
    _require(request, VIEW, "see the roster")
    return roster.coverage(db, _day(day), plant_id)


@router.get("/people")
def list_people(request: Request, db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Everybody the roster can place, and where they currently sit.

    Its own endpoint rather than the operator register's, because rostering
    somebody does not require the right to read their medical record — and
    borrowing the register's list would have quietly made it require that.
    """
    _require(request, VIEW, "see the roster")
    return [dict(r) for r in db.execute(text("""
        SELECT o.operator_id, o.operator_ref, o.designation, p.display_name,
               rp.code AS pattern_code, rp.name AS pattern_name,
               ra.effective_from,
               -- What a picker needs to narrow two hundred names to the ten
               -- worth reading: the contractor who employs him, the department
               -- he sits in, and the job he is classified as.
               t.name  AS trade,
               e.display_name AS employer,
               ou.name AS department,
               -- The machines he is already on. Somebody being offered for a
               -- second machine should be offered with that visible, because
               -- one man on four tippers is a plan that cannot happen and the
               -- screen is where it gets noticed.
               COALESCE((
                 SELECT json_agg(a2.fleet_code ORDER BY a2.fleet_code)
                   FROM operator_assignment oa2
                   JOIN asset a2 ON a2.asset_id = oa2.asset_id
                  WHERE oa2.operator_id = o.operator_id AND oa2.status = 'ACTIVE'
               ), '[]'::json) AS assigned_to
        FROM operator o
        JOIN party p ON p.party_id = o.party_id
        LEFT JOIN trade t ON t.trade_id = o.trade_id
        LEFT JOIN party e ON e.party_id = o.employer_party_id
        LEFT JOIN org_unit ou ON ou.org_unit_id = o.org_unit_id
        LEFT JOIN roster_assignment ra
               ON ra.operator_id = o.operator_id AND ra.effective_to IS NULL
        LEFT JOIN roster_pattern rp ON rp.pattern_id = ra.pattern_id
        WHERE o.profile_status = 'ACTIVE'
        ORDER BY p.display_name
    """)).mappings()]


# ── leave ────────────────────────────────────────────────────────────────────
@router.get("/leave-types")
def list_leave_types(request: Request, db: Session = Depends(get_minehub_db)) -> list[dict]:
    _require(request, VIEW, "see the roster")
    return [dict(r) for r in db.execute(text("""
        SELECT lt.*,
               (SELECT count(*) FROM leave_request lr
                 WHERE lr.leave_type_id = lt.leave_type_id
                   AND lr.status = 'APPROVED'
                   AND lr.from_date >= date_trunc('year', CURRENT_DATE)) AS taken_this_year
        FROM leave_type lt ORDER BY lt.is_active DESC, lt.sort_order, lt.name
    """)).mappings()]


@router.post("/leave-types")
def create_leave_type(request: Request, body: dict = Body(...),
                      db: Session = Depends(get_minehub_db)) -> dict:
    """Define a kind of leave.

    Nothing is seeded. What counts as casual leave at Kaliapani is a matter for
    Kaliapani, and a list invented here would be wrong in a way that only shows
    up when somebody is refused a day they were entitled to.
    """
    _require(request, MANAGE, "manage the roster")
    code = (body.get("code") or "").strip().upper()
    if not code:
        raise HTTPException(400, "A leave type needs a short code.")
    row = db.execute(text("""
        INSERT INTO leave_type (code, name, description, is_paid, annual_quota,
                                blocks_deployment, needs_approval, colour,
                                sort_order, created_by)
        VALUES (:c, :n, :d, :paid, :quota, :blocks, :approval, :col, :sort, :by)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name, description = EXCLUDED.description,
            is_paid = EXCLUDED.is_paid, annual_quota = EXCLUDED.annual_quota,
            blocks_deployment = EXCLUDED.blocks_deployment,
            needs_approval = EXCLUDED.needs_approval, colour = EXCLUDED.colour
        RETURNING *
    """), {"c": code, "n": body.get("name") or code, "d": body.get("description"),
           "paid": body.get("is_paid", True), "quota": body.get("annual_quota"),
           "blocks": body.get("blocks_deployment", True),
           "approval": body.get("needs_approval", True),
           "col": body.get("colour"), "sort": body.get("sort_order", 100),
           "by": _actor(request)}).mappings().first()
    db.commit()
    return dict(row)


@router.get("/leave")
def list_leave(request: Request,
               status: str | None = Query(None),
               operator_id: int | None = Query(None),
               from_date: str | None = Query(None),
               to_date: str | None = Query(None),
               db: Session = Depends(get_minehub_db)) -> list[dict]:
    _require(request, VIEW, "see the roster")
    rows = db.execute(text("""
        SELECT lr.*, lt.code AS type_code, lt.name AS type_name, lt.colour,
               lt.is_paid, lt.blocks_deployment,
               p.display_name, o.operator_ref, o.designation
        FROM leave_request lr
        JOIN leave_type lt ON lt.leave_type_id = lr.leave_type_id
        JOIN operator o    ON o.operator_id = lr.operator_id
        JOIN party p       ON p.party_id = o.party_id
        WHERE (CAST(:status AS text) IS NULL OR lr.status = CAST(:status AS text))
          AND (CAST(:op AS bigint) IS NULL OR lr.operator_id = CAST(:op AS bigint))
          AND (CAST(:from AS date) IS NULL OR lr.to_date   >= CAST(:from AS date))
          AND (CAST(:to   AS date) IS NULL OR lr.from_date <= CAST(:to   AS date))
        ORDER BY CASE lr.status WHEN 'SUBMITTED' THEN 0 ELSE 1 END,
                 lr.from_date DESC
        LIMIT 500
    """), {"status": status, "op": operator_id,
           "from": from_date, "to": to_date}).mappings().all()
    return [dict(r) for r in rows]


def _leave_days(from_date: date, to_date: date,
                half_start: bool, half_end: bool) -> float:
    days = (to_date - from_date).days + 1
    if half_start:
        days -= 0.5
    if half_end and to_date != from_date:
        days -= 0.5
    return max(0.5, days)


@router.post("/leave")
def apply_leave(request: Request, body: dict = Body(...),
                db: Session = Depends(get_minehub_db)) -> dict:
    """Raise a leave request.

    A request that clashes with one already approved is refused here with the
    reference of the clash, rather than being allowed through to fail on a
    database constraint whose message means nothing to a supervisor.
    """
    _require(request, APPLY, "apply for leave")

    operator_id = body.get("operator_id")
    leave_type_id = body.get("leave_type_id")
    if not operator_id or not leave_type_id:
        raise HTTPException(400, "Choose who is going, and what kind of leave.")

    from_date, to_date = _day(body.get("from_date")), _day(body.get("to_date"))
    if to_date < from_date:
        raise HTTPException(400, "The last day of the leave is before the first.")

    clash = db.execute(text("""
        SELECT leave_ref, from_date, to_date FROM leave_request
        WHERE operator_id = :o AND status = 'APPROVED'
          AND daterange(from_date, to_date, '[]') && daterange(:f, :t, '[]')
        LIMIT 1
    """), {"o": operator_id, "f": from_date, "t": to_date}).mappings().first()
    if clash:
        raise HTTPException(409,
            f"They already have approved leave over those dates "
            f"({clash['leave_ref']}, {clash['from_date']:%d %b} to {clash['to_date']:%d %b}).")

    needs = db.execute(text("SELECT needs_approval FROM leave_type WHERE leave_type_id = :t"),
                       {"t": leave_type_id}).scalar()
    status = body.get("status") or ("SUBMITTED" if needs else "APPROVED")

    row = db.execute(text("""
        INSERT INTO leave_request (leave_ref, operator_id, leave_type_id, from_date, to_date,
                                   half_day_start, half_day_end, days, reason, status,
                                   applied_by, applied_at, is_retrospective,
                                   decided_by, decided_at)
        VALUES (next_leave_ref(), :o, :t, :f, :to, :hs, :he, :days, :r, :st,
                :by, now(), :retro,
                CASE WHEN :st = 'APPROVED' THEN :by END,
                CASE WHEN :st = 'APPROVED' THEN now() END)
        RETURNING leave_request_id, leave_ref, status, days
    """), {"o": operator_id, "t": leave_type_id, "f": from_date, "to": to_date,
           "hs": bool(body.get("half_day_start")), "he": bool(body.get("half_day_end")),
           "days": _leave_days(from_date, to_date, bool(body.get("half_day_start")),
                               bool(body.get("half_day_end"))),
           "r": body.get("reason"), "st": status, "by": _actor(request),
           "retro": to_date < date.today()}).mappings().first()

    _event(db, request, "LEAVE_APPLIED",
           payload={"leave_ref": row["leave_ref"], "operator_id": operator_id,
                    "from": from_date.isoformat(), "to": to_date.isoformat(),
                    "status": row["status"]})
    db.commit()
    return dict(row)


@router.post("/leave/{leave_request_id}/decide")
def decide_leave(leave_request_id: int, request: Request, body: dict = Body(...),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """Approve, reject or cancel.

    Approving somebody who is on a machine right now does not quietly release
    them — it says so, and leaves the release to a human, because pulling an
    operator off a running excavator from a leave screen is not a decision this
    should be making on its own.
    """
    _require(request, APPROVE, "approve leave")

    decision = (body.get("status") or "").upper()
    if decision not in ("APPROVED", "REJECTED", "CANCELLED"):
        raise HTTPException(400, "A decision is approve, reject or cancel.")

    row = db.execute(text("""
        UPDATE leave_request
           SET status = :st, decided_by = :by, decided_at = now(),
               decision_note = :note, updated_at = now()
         WHERE leave_request_id = :id
        RETURNING leave_request_id, leave_ref, operator_id, status, from_date, to_date
    """), {"st": decision, "by": _actor(request),
           "note": body.get("note"), "id": leave_request_id}).mappings().first()
    if not row:
        raise HTTPException(404, "That leave request no longer exists.")

    warning = None
    if decision == "APPROVED" and row["from_date"] <= date.today() <= row["to_date"]:
        live = db.execute(text("""
            SELECT d.deployment_ref, a.fleet_code FROM deployment d
            JOIN asset a ON a.asset_id = d.asset_id
            WHERE d.operator_id = :o AND d.status IN ('READY', 'RUNNING', 'PAUSED')
            LIMIT 1
        """), {"o": row["operator_id"]}).mappings().first()
        if live:
            warning = (f"They are on {live['fleet_code']} right now "
                       f"({live['deployment_ref']}). Release them on the shift board "
                       f"— this has not done it for you.")

    _event(db, request, f"LEAVE_{decision}", payload={"leave_ref": row["leave_ref"]})
    db.commit()
    return {**dict(row), "warning": warning}


# ── the calendar ─────────────────────────────────────────────────────────────
@router.get("/holidays")
def list_holidays(request: Request, year: int | None = Query(None),
                  db: Session = Depends(get_minehub_db)) -> list[dict]:
    _require(request, VIEW, "see the roster")
    return [dict(r) for r in db.execute(text("""
        SELECT h.*, pl.name AS plant_name
        FROM holiday h LEFT JOIN plant pl ON pl.plant_id = h.plant_id
        WHERE EXTRACT(YEAR FROM h.holiday_date) = COALESCE(CAST(:yr AS int),
                                                           EXTRACT(YEAR FROM CURRENT_DATE))
        ORDER BY h.holiday_date
    """), {"yr": year}).mappings()]


@router.post("/holidays")
def add_holiday(request: Request, body: dict = Body(...),
                db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, MANAGE, "manage the roster")
    entries = body.get("holidays") or [body]
    saved = []
    for entry in entries:
        if not entry.get("holiday_date") or not entry.get("name"):
            continue
        row = db.execute(text("""
            INSERT INTO holiday (holiday_date, name, plant_id, kind, stops_work,
                                 remarks, created_by)
            VALUES (CAST(:d AS date), :n, :p, :k, :stops, :r, :by)
            ON CONFLICT (holiday_date, plant_id) DO UPDATE SET
                name = EXCLUDED.name, kind = EXCLUDED.kind,
                stops_work = EXCLUDED.stops_work, remarks = EXCLUDED.remarks
            RETURNING *
        """), {"d": entry["holiday_date"], "n": entry["name"],
               "p": entry.get("plant_id"), "k": entry.get("kind", "PUBLIC"),
               "stops": entry.get("stops_work", True), "r": entry.get("remarks"),
               "by": _actor(request)}).mappings().first()
        saved.append(dict(row))
    _event(db, request, "HOLIDAY_SET", payload={"count": len(saved)})
    db.commit()
    return {"ok": True, "saved": len(saved), "holidays": saved}


@router.delete("/holidays/{holiday_id}")
def remove_holiday(holiday_id: int, request: Request,
                   db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, MANAGE, "manage the roster")
    db.execute(text("DELETE FROM holiday WHERE holiday_id = :id"), {"id": holiday_id})
    db.commit()
    return {"ok": True}


# -- the schedule, as a spreadsheet -------------------------------------------
# The mine keeps its roster in Excel today, and will keep a copy there for a
# long time after this. Refusing to read or write that file would not stop the
# spreadsheet existing -- it would only mean the two drift apart, which is
# worse than either alone.

# A day with no pattern behind it reads as a dash rather than a blank, so the
# spreadsheet cannot be mistaken for one where somebody simply forgot to fill
# a column in.
EXPORT_STATE = {"REST": "REST", "LEAVE": "LEAVE", "HOLIDAY": "HOL"}
EXPORT_UNKNOWN = "-"

# The workbook's colours, matching the board's, because a roster printed out and
# a roster on screen are the same roster and a supervisor should not have to
# learn it twice. Morning is gold, the afternoon sky, the night indigo, the
# general shift teal — and leave stays amber, which is why morning is not.
#
# Paler than the screen's: Excel has no opacity, and a fill that reads as a tint
# at 15% on a monitor is a solid block on paper.
SHIFT_FILL = {
    "MORNING":   "FDF3D6",
    "AFTERNOON": "DCEEF9",
    "NIGHT":     "E2E3F7",
    "GENERAL":   "D6F0EC",
    "OTHER":     "DCF2E6",
}


# Where the day columns start in the Roster grid: after Operator, Employee ID,
# Reference, Role and Pattern. Named because the export writes it, the import
# reads it, and the two drifting apart silently is how a grid import starts
# putting Thursday's shift on Wednesday.
FIRST_DAY_COL = 6


def _short_code(code: str) -> str:
    """The one letter a roster gets written in. GENERAL is G."""
    return code if len(code) <= 2 else code[0]


def _shift_band(code: str | None, start_time=None) -> str:
    """Which part of the day a shift belongs to — the same rule as the screen.

    By the clock first, so a mine calling its shifts 1, 2 and 3 is coloured the
    same as one calling them A, B and C.
    """
    c = (code or "").upper()
    if c.startswith("GEN"):
        return "GENERAL"
    if start_time is not None:
        hour = getattr(start_time, "hour", None)
        if hour is not None:
            if 4 <= hour < 12:
                return "MORNING"
            if 12 <= hour < 19:
                return "AFTERNOON"
            return "NIGHT"
    return {"A": "MORNING", "B": "AFTERNOON", "C": "NIGHT"}.get(c, "OTHER")


@router.get("/export")
def export_roster(request: Request,
                  from_date: str | None = Query(None),
                  to_date: str | None = Query(None),
                  plant_id: int | None = Query(None),
                  operator_ids: str | None = Query(None),
                  db: Session = Depends(get_minehub_db)):
    """The roster as a workbook: the grid to read, the assignments to edit.

    Two sheets on purpose. The grid is what people want to look at and print,
    one column per day with the shift letter in the cell. The assignments sheet
    is the one that can be changed and brought back -- five columns, because a
    roster is edited by saying who is on which pattern from when, not by
    colouring in three hundred squares.
    """
    _require(request, VIEW, "see the roster")
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    start = _day(from_date)
    end = _day(to_date) if to_date else start + timedelta(days=30)
    if (end - start).days > 366:
        raise HTTPException(400, "Ask for at most a year at a time.")

    # Who the screen was showing when the button was pressed.
    #
    # It exported all 204 whatever was on screen, so somebody looking at one
    # department with two people ticked got a workbook of everybody and had to
    # find them in it. A download that ignores the filters is one somebody
    # filters again by hand.
    #
    # Empty means everybody, which is what no selection and no filter means.
    wanted = [int(x) for x in (operator_ids or "").split(",") if x.strip().isdigit()]

    people = [dict(r) for r in db.execute(text("""
        SELECT o.operator_id, o.operator_ref, p.display_name, o.designation,
               -- The number the muster, the gate and the face reader know this
               -- person by. A roster that goes round the office on paper is
               -- reconciled against attendance, and attendance speaks in this.
               (SELECT i.external_code FROM party_identity i
                 WHERE i.party_id = o.party_id AND i.system = 'CONTRACTOR'
                 ORDER BY i.party_identity_id LIMIT 1) AS attendance_id,
               rp.code AS pattern_code, ra.anchor_date, ra.effective_from
        FROM operator o
        JOIN party p ON p.party_id = o.party_id
        LEFT JOIN roster_assignment ra
               ON ra.operator_id = o.operator_id AND ra.effective_to IS NULL
        LEFT JOIN roster_pattern rp ON rp.pattern_id = ra.pattern_id
        WHERE o.profile_status = 'ACTIVE'
          AND (CAST(:ids AS bigint[]) IS NULL
               OR o.operator_id = ANY(CAST(:ids AS bigint[])))
        ORDER BY rp.code NULLS LAST, p.display_name
    """), {"ids": wanted or None}).mappings()]

    ids = [p["operator_id"] for p in people]
    board = roster.duty(db, start, end, ids, plant_id)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]

    shift_hours = {r["code"].upper(): r["start_time"] for r in db.execute(text(
        "SELECT DISTINCT ON (code) code, start_time FROM shift_calendar "
        "ORDER BY code, valid_from DESC")).mappings()}
    fills = {band: PatternFill("solid", fgColor=colour)
             for band, colour in SHIFT_FILL.items()}

    wb = Workbook()
    head = Font(bold=True, color="FFFFFF", size=10)
    navy = PatternFill("solid", fgColor="16233C")
    grey = PatternFill("solid", fgColor="EEF1F5")
    amber = PatternFill("solid", fgColor="FDF1DC")
    violet = PatternFill("solid", fgColor="EFE9FA")
    centre = Alignment(horizontal="center", vertical="center")
    edge = Side(style="thin", color="D8DEE8")
    thin = Border(left=edge, right=edge, top=edge, bottom=edge)

    grid = wb.active
    grid.title = "Roster"
    # The day headers are real dates formatted to read as "25 Sep", not text
    # that looks like one. Excel shows the same thing either way; the import
    # gets an unambiguous date instead of guessing which year "25 Sep" is.
    grid.append(["Operator", "Employee ID", "Reference", "Role", "Pattern"] + days)
    grid.append(["", "", "", "", ""] + [d.strftime("%a") for d in days])
    for i in range(len(days)):
        header = grid.cell(row=1, column=FIRST_DAY_COL + i)
        header.number_format = "dd mmm"

    for row in (1, 2):
        for cell in grid[row]:
            cell.font = head
            cell.fill = navy
            cell.alignment = centre
            cell.border = thin

    for person in people:
        cells = []
        for d in days:
            cell = (board.get(person["operator_id"]) or {}).get(d.isoformat()) or {}
            state = cell.get("state")
            cells.append(cell.get("shift") if state == "ON"
                         else EXPORT_STATE.get(state or "", EXPORT_UNKNOWN))
        grid.append([person["display_name"], person["attendance_id"] or "",
                     person["operator_ref"] or "",
                     person["designation"] or "",
                     person["pattern_code"] or "NOT ROSTERED"] + cells)

    for r in range(3, 3 + len(people)):
        for c in range(FIRST_DAY_COL, FIRST_DAY_COL + len(days)):
            cell = grid.cell(row=r, column=c)
            cell.alignment = centre
            cell.border = thin
            value = str(cell.value or "")
            if value == "REST":
                cell.fill = grey
            elif value == "LEAVE":
                cell.fill = amber
            elif value == "HOL":
                cell.fill = violet
            elif value and value != EXPORT_UNKNOWN:
                # A working day. Coloured by which shift it is, so a fortnight
                # of the night crew is one band down the page rather than
                # fourteen letters to read.
                cell.fill = fills[_shift_band(value, shift_hours.get(value.upper()))]
                cell.font = Font(bold=True, size=10)

    for col, width in zip("ABCDE", (26, 13, 15, 20, 14)):
        grid.column_dimensions[col].width = width
    for i in range(len(days)):
        grid.column_dimensions[get_column_letter(FIRST_DAY_COL + i)].width = 6
    grid.freeze_panes = f"{get_column_letter(FIRST_DAY_COL)}3"

    # Typing a letter colours its own square.
    #
    # The export colours what the roster already says; the point of the grid is
    # that somebody edits it, and a letter typed into it stayed white. These
    # rules live in the file, so the colour follows the typing on a machine that
    # has never heard of this application — which is where the sheet ends up.
    # bgColor, not fgColor.
    #
    # A conditional format is a "differential" format, and Excel paints a solid
    # differential fill from its background colour. openpyxl will accept a
    # PatternFill built the ordinary way and write fgColor alone, which Excel
    # renders as no fill — the rules fire, the letters stay white, and nothing
    # anywhere says why. Found by reading the styles.xml the export produced.
    def typed_fill(colour: str) -> PatternFill:
        return PatternFill(patternType="solid", bgColor=colour, fgColor=colour)

    last = get_column_letter(FIRST_DAY_COL + len(days) - 1)
    span = f"{get_column_letter(FIRST_DAY_COL)}3:{last}{2 + len(people)}"
    for code, start_time in sorted(shift_hours.items()):
        band = _shift_band(code, start_time)
        grid.conditional_formatting.add(span, FormulaRule(
            # Case-insensitive, and G is taken as GENERAL, the same as the
            # import does. Somebody writing a roster by hand writes g.
            formula=[f'EXACT(UPPER(TRIM({get_column_letter(FIRST_DAY_COL)}3)),"{code}")'],
            fill=typed_fill(SHIFT_FILL[band]), stopIfTrue=True))
        short = _short_code(code)
        if short != code:
            grid.conditional_formatting.add(span, FormulaRule(
                formula=[f'EXACT(UPPER(TRIM({get_column_letter(FIRST_DAY_COL)}3)),"{short}")'],
                fill=typed_fill(SHIFT_FILL[band]), stopIfTrue=True))
    grid.conditional_formatting.add(span, FormulaRule(
        formula=[f'EXACT(UPPER(TRIM({get_column_letter(FIRST_DAY_COL)}3)),"REST")'],
        fill=typed_fill("EEF1F5"), stopIfTrue=True))

    # Sheet two: the editable one.
    edit = wb.create_sheet("Assignments")
    edit.append(["Operator reference", "Name", "Pattern code",
                 "Effective from", "Anchor date"])
    for cell in edit[1]:
        cell.font = head
        cell.fill = navy
    for person in people:
        edit.append([person["operator_ref"] or "", person["display_name"],
                     person["pattern_code"] or "",
                     person["effective_from"], person["anchor_date"]])
    for col, width in zip("ABCDE", (22, 26, 18, 16, 16)):
        edit.column_dimensions[col].width = width
    edit.freeze_panes = "A2"

    # Sheet three: the days set by hand, which is how this mine actually
    # rosters. Assignments edits a pattern; this edits a square.
    #
    # Every day in the window for everybody would be two hundred rows times
    # thirty and nobody edits that. Only the days somebody has decided are
    # listed — plus, when there are none, one example row so the sheet shows
    # its own shape instead of being an empty grid with a header.
    day_sheet = wb.create_sheet("Days")
    day_sheet.append(["Operator reference", "Name", "Date", "Shift"])
    for cell in day_sheet[1]:
        cell.font = head
        cell.fill = navy

    by_hand = [dict(r) for r in db.execute(text("""
        SELECT o.operator_ref, p.display_name, rd.on_date, rd.shift_code
          FROM roster_day rd
          JOIN operator o ON o.operator_id = rd.operator_id
          JOIN party p    ON p.party_id = o.party_id
         WHERE rd.on_date BETWEEN :f AND :t
         ORDER BY p.display_name, rd.on_date
    """), {"f": start, "t": end}).mappings()]

    for row in by_hand:
        day_sheet.append([row["operator_ref"] or "", row["display_name"],
                          row["on_date"], row["shift_code"] or "REST"])
        cell = day_sheet.cell(row=day_sheet.max_row, column=4)
        cell.alignment = centre
        if row["shift_code"]:
            cell.fill = fills[_shift_band(row["shift_code"],
                                          shift_hours.get(row["shift_code"].upper()))]
        else:
            cell.fill = grey

    if not by_hand and people:
        example = people[0]
        day_sheet.append([example["operator_ref"] or "", example["display_name"],
                          start, sorted(shift_hours)[0] if shift_hours else "A"])
        note = day_sheet.cell(row=day_sheet.max_row, column=6)
        note.value = ("Example row — change it or delete it. "
                      "Nothing here has been applied.")
        note.font = Font(italic=True, size=9, color="8A94A6")

    for col, width in zip("ABCD", (22, 26, 14, 12)):
        day_sheet.column_dimensions[col].width = width
    day_sheet.freeze_panes = "A2"

    # Sheet four: what the codes mean, so the file explains itself once it is
    # away from the application that made it.
    key = wb.create_sheet("Key")
    key.append(["This file", ""])
    key.append(["Roster", "One column per day. A letter is the shift worked."])
    key.append(["Assignments", "The editable sheet. Change the pattern code or "
                               "the dates and import this file back."])
    key.append(["", "Rows are matched on the operator reference, never the name."])
    key.append(["Days", "The other editable sheet, one row per day set by hand. "
                        "Put a shift code in the Shift column, or REST for a "
                        "rest day, or leave it empty to take the decision off "
                        "that day entirely."])
    key.append(["", "Add rows to roster more days. Delete a row and nothing "
                    "happens to that day - deleting from a spreadsheet is too "
                    "easy to do by accident to be how a roster is undone."])
    key.append([])
    key.append(["Patterns defined", ""])
    for r in db.execute(text(
            "SELECT code, name, cycle_days FROM roster_pattern WHERE is_active "
            "ORDER BY code")).mappings():
        key.append([r["code"], f"{r['name']} - {r['cycle_days']}-day cycle"])
    key.append([])
    key.append(["Shifts this mine runs", ""])
    for r in db.execute(text(
            "SELECT code, name, start_time, end_time FROM shift_calendar "
            "WHERE valid_to IS NULL OR valid_to >= CURRENT_DATE "
            "ORDER BY start_time")).mappings():
        key.append([r["code"], f"{r['name']} - {r['start_time']} to {r['end_time']}"])
    key.column_dimensions["A"].width = 22
    key.column_dimensions["B"].width = 64
    for cell in key["A"]:
        cell.font = Font(bold=True, size=10)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    name = f"Kaliapani-roster-{start:%Y%m%d}-{end:%Y%m%d}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def _as_date(value, fallback):
    """A date out of a spreadsheet cell, which could be anything."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value in (None, ""):
        return fallback
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return fallback


def _shift_written(value, known: set[str]) -> tuple[str | None, str | None]:
    """What somebody meant by what they typed in a shift cell.

    Returns (intent, complaint). The intent is a shift code, None for a rest
    day, or "CLEAR" for no decision at all.

    Somebody writing a roster by hand writes g, not GENERAL, and does not hold
    shift while doing it. Both are accepted, because refusing them teaches
    people the file is fussy rather than that they made a mistake.
    """
    text_value = str(value or "").strip().upper()
    if text_value in ("", "-", "BLANK", "NONE", "NOT ROSTERED"):
        return "CLEAR", None
    if text_value in ("REST", "R", "OFF", "\u00b7"):
        return None, None
    if text_value in known:
        return text_value, None
    # A single letter standing for a longer code: G for GENERAL.
    matches = [c for c in known if _short_code(c) == text_value]
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, (f"{text_value} could mean any of "
                      f"{', '.join(sorted(matches))}. Write the code in full.")
    return None, (f"This mine has no shift called {text_value}. It runs: "
                  f"{', '.join(sorted(known))}, or REST, or leave it empty.")


def _read_grid_sheet(sheet, db) -> tuple[list[dict], list[dict]]:
    """Read the Roster grid: one row per person, one column per day.

    This is the sheet people edit, because it is the one that looks like a
    roster. Reading only the tidy list beside it meant somebody could type a
    fortnight of shifts into the grid, import the file, and be told nothing had
    changed — which is worse than an error, because it looks like it worked.
    """
    people = {}
    for r in db.execute(text("""
        SELECT o.operator_id, o.operator_ref, p.display_name
          FROM operator o JOIN party p ON p.party_id = o.party_id
         WHERE o.profile_status = 'ACTIVE' AND o.operator_ref IS NOT NULL
    """)).mappings():
        people[r["operator_ref"].strip().upper()] = dict(r)

    known = {r[0].upper() for r in db.execute(
        text("SELECT code FROM shift_calendar")).all()}
    existing = {(r["operator_id"], r["on_date"]): r["shift_code"]
                for r in db.execute(text(
                    "SELECT operator_id, on_date, shift_code FROM roster_day")).mappings()}

    # Where the reference lives, and where the days start, read from the header
    # rather than assumed.
    #
    # They were positions until a file exported before the Employee ID column
    # existed came back: every row was rejected as an unknown reference,
    # because the reader was looking at Role. A workbook that has been round
    # the office is older than the code reading it more often than not.
    ref_col, first_day = None, None
    for col in range(1, sheet.max_column + 1):
        label = str(sheet.cell(row=1, column=col).value or "").strip().lower()
        if label.startswith("reference") or label.endswith("reference"):
            ref_col = col
        elif label and ref_col and first_day is None and label not in (
                "operator", "employee id", "role", "pattern", "name"):
            first_day = col
    if ref_col is None:
        return [], [{"row": 1, "ref": "(header)",
                     "why": "This sheet has no Reference column, so its rows "
                            "cannot be matched to anybody."}]
    if first_day is None:
        return [], []

    # The day columns, from the header. Real dates where the export wrote them;
    # a written "25 Sep" is read as a date in the year the months imply, which
    # is what a file exported before this change carries.
    columns: dict[int, date] = {}
    unreadable_headers = []
    year = date.today().year
    previous_month = None
    for col in range(first_day, sheet.max_column + 1):
        raw = sheet.cell(row=1, column=col).value
        if raw in (None, ""):
            continue
        when = raw.date() if isinstance(raw, datetime) else raw
        if isinstance(when, date):
            columns[col] = when
            continue
        try:
            parsed = datetime.strptime(str(raw).strip(), "%d %b")
        except ValueError:
            unreadable_headers.append(str(raw))
            continue
        if previous_month is not None and parsed.month < previous_month:
            year += 1
        previous_month = parsed.month
        columns[col] = date(year, parsed.month, parsed.day)

    rows, problems = [], []
    if unreadable_headers:
        problems.append({"row": 1, "ref": "(header)",
                         "why": "These day columns could not be read as dates: "
                                + ", ".join(unreadable_headers[:6])
                                + ". Export the roster again and edit that file."})

    for n in range(3, sheet.max_row + 1):
        ref = str(sheet.cell(row=n, column=ref_col).value or "").strip().upper()
        if not ref:
            continue
        person = people.get(ref)
        if not person:
            problems.append({"row": n, "ref": ref,
                             "why": "No active operator has that reference."})
            continue

        for col, on_date in columns.items():
            wanted, complaint = _shift_written(sheet.cell(row=n, column=col).value, known)
            if complaint:
                problems.append({"row": n, "ref": ref,
                                 "why": f"{on_date.isoformat()}: {complaint}"})
                continue

            was = existing.get((person["operator_id"], on_date), "__none__")
            if (was == "__none__" and wanted == "CLEAR") or was == wanted:
                continue

            rows.append({"row": n, "ref": ref, "display_name": person["display_name"],
                         "operator_id": person["operator_id"],
                         "on_date": on_date.isoformat(),
                         "from_shift": None if was == "__none__" else (was or "REST"),
                         "to_shift": "blank" if wanted == "CLEAR" else (wanted or "REST")})
    return rows, problems


def _read_day_sheet(sheet, db) -> tuple[list[dict], list[dict]]:
    """Read a Days sheet: reference, name, date, shift.

    Returns what would change and what cannot be read, and writes nothing. The
    caller decides whether this is a dry run — the same rule the rest of the
    import follows, because nobody is ever certain about a spreadsheet that has
    been round the office.
    """
    people = {r["operator_ref"].strip().upper(): dict(r) for r in db.execute(text("""
        SELECT o.operator_id, o.operator_ref, p.display_name
          FROM operator o JOIN party p ON p.party_id = o.party_id
         WHERE o.profile_status = 'ACTIVE' AND o.operator_ref IS NOT NULL
    """)).mappings()}
    known_shifts = {r[0].upper() for r in db.execute(
        text("SELECT code FROM shift_calendar")).all()}

    existing = {(r["operator_id"], r["on_date"]): r["shift_code"]
                for r in db.execute(text(
                    "SELECT operator_id, on_date, shift_code FROM roster_day")).mappings()}

    rows, problems = [], []
    for n, raw in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        if raw is None or all(v in (None, "") for v in raw[:4]):
            continue
        ref, name, when, shift = (list(raw) + [None] * 4)[:4]
        ref = str(ref or "").strip().upper()
        person = people.get(ref)
        if not person:
            problems.append({"row": n, "ref": ref or "(blank)",
                             "why": "No active operator has that reference."})
            continue

        on_date = when.date() if isinstance(when, datetime) else when
        if isinstance(on_date, str):
            try:
                on_date = date.fromisoformat(on_date.strip()[:10])
            except ValueError:
                on_date = None
        if not isinstance(on_date, date):
            problems.append({"row": n, "ref": ref,
                             "why": f"{when!r} is not a date this can read. "
                                    "Use a real date cell, or YYYY-MM-DD."})
            continue

        wanted, complaint = _shift_written(shift, known_shifts)
        if complaint:
            problems.append({"row": n, "ref": ref, "why": complaint})
            continue

        was = existing.get((person["operator_id"], on_date), "__none__")
        already = (was == "__none__" and wanted == "CLEAR") or (was == wanted)
        if already:
            continue

        rows.append({"row": n, "ref": ref, "display_name": person["display_name"],
                     "operator_id": person["operator_id"],
                     "on_date": on_date.isoformat(),
                     "from_shift": None if was == "__none__" else (was or "REST"),
                     "to_shift": "blank" if wanted == "CLEAR" else (wanted or "REST")})
    return rows, problems


def _apply_day_rows(rows: list[dict], request: Request, db) -> None:
    """Write what _read_day_sheet found, through the same paths the screen uses."""
    setting = [r for r in rows if r["to_shift"] != "blank"]
    clearing = [r for r in rows if r["to_shift"] == "blank"]

    by_shift: dict[str, list[dict]] = {}
    for r in setting:
        by_shift.setdefault(r["to_shift"], []).append(r)

    for shift, group in by_shift.items():
        set_days(request, body={
            "cells": [{"operator_id": r["operator_id"], "date": r["on_date"]}
                      for r in group],
            "shift": None if shift == "REST" else shift,
            "reason": "imported from a workbook",
        }, db=db)

    if clearing:
        clear_days(request, body={
            "cells": [{"operator_id": r["operator_id"], "date": r["on_date"]}
                      for r in clearing]}, db=db)


@router.post("/import")
async def import_roster(request: Request, file: UploadFile = File(...),
                        dry_run: bool = Query(True),
                        db: Session = Depends(get_minehub_db)) -> dict:
    """Read an Assignments sheet back in.

    A dry run by default, and the screen shows what would change before
    anything does. An import that writes first and reports afterwards is one
    nobody dares use on a file they are not certain about -- and nobody is ever
    certain about a spreadsheet that has been round the office.

    Rows are matched on the operator reference, never on the name. Two people
    called Sahoo is not a hypothetical at a mine this size, and a name match
    would put one of them on the other's roster.
    """
    _require(request, MANAGE, "manage the roster")
    from io import BytesIO

    from openpyxl import load_workbook

    raw = await file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(400, "That file is larger than 10 MB.")
    try:
        wb = load_workbook(BytesIO(raw), data_only=True)
    except Exception:                                  # noqa: BLE001
        raise HTTPException(400, "That does not open as an Excel workbook.")

    # A workbook carrying a Days sheet is a roster edited square by square,
    # which is how this mine works before it has any patterns. Both sheets may
    # be present and both are read: they change different things and a file
    # that has been round the office will have whichever the last person used.
    day_rows, day_problems = [], []
    if "Days" in wb.sheetnames:
        day_rows, day_problems = _read_day_sheet(wb["Days"], db)

    # The grid too, because that is the sheet that looks like a roster and so
    # the sheet people edit. Read after the Days list and merged onto it, so a
    # file carrying both ends with the grid winning on any day they disagree —
    # the grid is the one somebody was looking at.
    if "Roster" in wb.sheetnames:
        grid_rows, grid_problems = _read_grid_sheet(wb["Roster"], db)
        by_cell = {(r["operator_id"], r["on_date"]): r for r in day_rows}
        for r in grid_rows:
            by_cell[(r["operator_id"], r["on_date"])] = r
        day_rows = list(by_cell.values())
        day_problems += grid_problems

    if "Assignments" not in wb.sheetnames and (day_rows or day_problems):
        # A Days-only workbook. Nothing to do on the pattern side, and falling
        # through to wb.active would read the Days sheet as assignments and
        # report every row as a problem.
        if not dry_run:
            _apply_day_rows(day_rows, request, db)
            db.commit()
        return {"dry_run": dry_run, "file": file.filename, "sheet": "Days",
                "changes": [], "problems": day_problems,
                "unchanged": 0, "summary": {},
                "day_changes": day_rows, "days_applied": 0 if dry_run else len(day_rows)}

    sheet = wb["Assignments"] if "Assignments" in wb.sheetnames else wb.active

    people = {}
    for r in db.execute(text("""
        SELECT o.operator_id, o.operator_ref, p.display_name
        FROM operator o JOIN party p ON p.party_id = o.party_id
        WHERE o.profile_status = 'ACTIVE' AND o.operator_ref IS NOT NULL
    """)).mappings():
        people[r["operator_ref"].strip().upper()] = dict(r)

    patterns = {r["code"].upper(): r["pattern_id"] for r in db.execute(text(
        "SELECT pattern_id, code FROM roster_pattern WHERE is_active")).mappings()}

    current = {r["operator_id"]: dict(r) for r in db.execute(text("""
        SELECT ra.operator_id, rp.code AS pattern_code, ra.effective_from, ra.anchor_date
        FROM roster_assignment ra
        JOIN roster_pattern rp ON rp.pattern_id = ra.pattern_id
        WHERE ra.effective_to IS NULL
    """)).mappings()}

    today = date.today()
    changes, problems, unchanged = [], [], 0

    for line, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        if not row or not any(row):
            continue
        ref = str(row[0] or "").strip().upper()
        pattern_code = str(row[2] or "").strip().upper() if len(row) > 2 else ""
        if not ref:
            continue

        person = people.get(ref)
        if not person:
            problems.append({"row": line, "ref": ref,
                             "why": "No active operator has that reference"})
            continue
        if not pattern_code:
            continue                        # left blank on purpose: leave them alone
        if pattern_code not in patterns:
            problems.append({"row": line, "ref": ref,
                             "why": f"There is no active pattern called {pattern_code}"})
            continue

        effective_from = _as_date(row[3] if len(row) > 3 else None, today)
        anchor = _as_date(row[4] if len(row) > 4 else None, effective_from)

        was = current.get(person["operator_id"])
        if (was and was["pattern_code"].upper() == pattern_code
                and was["effective_from"] == effective_from
                and was["anchor_date"] == anchor):
            unchanged += 1
            continue

        changes.append({
            "row": line, "operator_id": person["operator_id"], "ref": ref,
            "display_name": person["display_name"],
            "from_pattern": was["pattern_code"] if was else None,
            "to_pattern": pattern_code,
            "effective_from": effective_from.isoformat(),
            "anchor_date": anchor.isoformat(),
        })

    if not dry_run and changes:
        for change in changes:
            operator_id = change["operator_id"]
            effective_from = date.fromisoformat(change["effective_from"])
            db.execute(text("""
                UPDATE roster_assignment SET effective_to = :yesterday
                WHERE operator_id = :o AND effective_to IS NULL
                  AND effective_from <= :yesterday
            """), {"o": operator_id, "yesterday": effective_from - timedelta(days=1)})
            db.execute(text("""
                DELETE FROM roster_assignment
                WHERE operator_id = :o AND effective_to IS NULL
                  AND effective_from >= :from
            """), {"o": operator_id, "from": effective_from})
            db.execute(text("""
                INSERT INTO roster_assignment (operator_id, pattern_id, anchor_date,
                                               effective_from, remarks, created_by)
                VALUES (:o, :p, :anchor, :from, :note, :by)
            """), {"o": operator_id, "p": patterns[change["to_pattern"]],
                   "anchor": date.fromisoformat(change["anchor_date"]),
                   "from": effective_from,
                   "note": f"Imported from {file.filename}", "by": _actor(request)})

        _event(db, request, "ROSTER_IMPORTED",
               payload={"file": file.filename, "applied": len(changes),
                        "rejected": len(problems)})
        db.commit()

    # A workbook may carry both sheets, and both are honoured. Applied after
    # the assignments, so a file that moves somebody onto a pattern and then
    # sets one of their days by hand ends with the day winning — which is the
    # order the two mean when they disagree.
    if not dry_run and day_rows:
        _apply_day_rows(day_rows, request, db)
        db.commit()

    return {
        "dry_run": dry_run, "file": file.filename, "sheet": sheet.title,
        "changes": changes, "problems": problems + day_problems,
        "unchanged": unchanged,
        "day_changes": day_rows,
        "days_applied": 0 if dry_run else len(day_rows),
        "summary": {"would_change" if dry_run else "changed": len(changes),
                    "days" if dry_run else "days changed": len(day_rows),
                    "rejected": len(problems) + len(day_problems),
                    "already_right": unchanged},
    }


# -- one person's working life ------------------------------------------------
@router.get("/operators/{operator_id}/worklife")
def worklife(operator_id: int, request: Request,
             days: int = Query(90, ge=7, le=366),
             db: Session = Depends(get_minehub_db)) -> dict:
    """What this person has actually been doing, and what is planned for them.

    The operator register answers who somebody is — their licence, their
    assessments, their qualifications. This answers the other half: the shifts
    they worked, the machines they ran, the leave they took and the roster ahead
    of them. Kept apart deliberately, because rostering somebody should not
    require the right to read their medical record.
    """
    _require(request, VIEW, "see the roster")
    today = date.today()
    since = today - timedelta(days=days)

    person = db.execute(text("""
        SELECT o.operator_id, o.operator_ref, o.designation, o.approval_status,
               o.profile_status, o.joined_on, p.display_name, p.phone,
               pl.name AS plant, ou.name AS department
        FROM operator o
        JOIN party p ON p.party_id = o.party_id
        LEFT JOIN plant pl ON pl.plant_id = o.plant_id
        LEFT JOIN org_unit ou ON ou.org_unit_id = o.org_unit_id
        WHERE o.operator_id = :id
    """), {"id": operator_id}).mappings().first()
    if not person:
        raise HTTPException(404, "That operator is not on the register.")

    # The roster, a fortnight back and a fortnight forward: enough to see the
    # pattern they are on without asking for a year of it.
    board = roster.duty(db, today - timedelta(days=14), today + timedelta(days=14),
                        [operator_id])
    ahead = board.get(operator_id, {})

    history = [dict(r) for r in db.execute(text("""
        SELECT d.deployment_id, d.deployment_ref, d.status, d.started_at, d.ended_at,
               d.start_reading, d.end_reading, d.activity,
               a.fleet_code, a.asset_ref, t.name AS asset_type,
               si.production_day, sc.code AS shift_code
        FROM deployment d
        JOIN asset a ON a.asset_id = d.asset_id
        LEFT JOIN asset_type t ON t.asset_type_id = a.asset_type_id
        LEFT JOIN shift_instance si ON si.shift_instance_id = d.shift_instance_id
        LEFT JOIN shift_calendar sc ON sc.shift_id = si.shift_id
        WHERE d.operator_id = :id AND COALESCE(si.production_day, d.started_at::date) >= :since
        ORDER BY COALESCE(si.production_day, d.started_at::date) DESC, d.started_at DESC
        LIMIT 200
    """), {"id": operator_id, "since": since}).mappings()]

    leave = [dict(r) for r in db.execute(text("""
        SELECT lr.leave_request_id, lr.leave_ref, lr.from_date, lr.to_date, lr.days,
               lr.status, lr.reason, lt.name AS type_name, lt.code AS type_code,
               lt.is_paid, lt.annual_quota
        FROM leave_request lr
        JOIN leave_type lt ON lt.leave_type_id = lr.leave_type_id
        WHERE lr.operator_id = :id
          AND lr.from_date >= date_trunc('year', CURRENT_DATE)
        ORDER BY lr.from_date DESC
    """), {"id": operator_id}).mappings()]

    # How many days of each kind have been used this year, against the quota the
    # mine set — a balance for planning, never a payroll figure. SAP owns that.
    used: dict[str, dict] = {}
    for row in leave:
        if row["status"] != "APPROVED":
            continue
        bucket = used.setdefault(row["type_code"], {
            "name": row["type_name"], "quota": float(row["annual_quota"] or 0) or None,
            "taken": 0.0})
        bucket["taken"] += float(row["days"] or 0)

    # What they can run, so the dashboard can say what to deploy them on without
    # a second call to the register.
    classes = [dict(r) for r in db.execute(text("""
        SELECT c.asset_type_id, c.level, c.rating, c.valid_upto, c.next_assessment_due,
               t.name AS asset_type,
               (SELECT count(*) FROM asset a
                 WHERE a.asset_type_id = c.asset_type_id
                   AND COALESCE(a.status, 'ACTIVE') IN (SELECT code FROM asset_stage WHERE in_fleet)) AS machines
        FROM operator_competency c
        JOIN asset_type t ON t.asset_type_id = c.asset_type_id
        WHERE c.operator_id = :id AND c.dimension = 'OVERALL'
          AND c.asset_id IS NULL AND c.status = 'ACTIVE'
        ORDER BY c.level DESC NULLS LAST, t.name
    """), {"id": operator_id}).mappings()]

    live = db.execute(text("""
        SELECT d.deployment_ref, d.status, d.started_at, a.fleet_code, t.name AS asset_type
        FROM deployment d
        JOIN asset a ON a.asset_id = d.asset_id
        LEFT JOIN asset_type t ON t.asset_type_id = a.asset_type_id
        WHERE d.operator_id = :id AND d.status IN ('READY', 'RUNNING', 'PAUSED')
        ORDER BY d.started_at DESC LIMIT 1
    """), {"id": operator_id}).mappings().first()

    # Which machines they have actually spent time on, which is the question an
    # appraisal asks and a list of deployments does not answer.
    on_machines: dict[str, dict] = {}
    for row in history:
        code = row["fleet_code"]
        seen = on_machines.setdefault(code, {"fleet_code": code,
                                             "asset_type": row["asset_type"],
                                             "shifts": 0, "last": None})
        seen["shifts"] += 1
        day = row["production_day"] or (row["started_at"].date() if row["started_at"] else None)
        if day and (seen["last"] is None or day > seen["last"]):
            seen["last"] = day

    return {
        "operator": dict(person),
        "roster": ahead,
        "today": ahead.get(today.isoformat()),
        "on_machine_now": dict(live) if live else None,
        "classes": classes,
        "deployments": history,
        "machines": sorted(on_machines.values(), key=lambda m: -m["shifts"]),
        "leave": leave,
        "leave_used": used,
        "window_days": days,
        "summary": {
            "shifts_worked": len({r["production_day"] for r in history if r["production_day"]}),
            "machines_run": len(on_machines),
            "classes_competent": len([c for c in classes if (c["level"] or 0) >= 2]),
            "leave_days_this_year": round(sum(b["taken"] for b in used.values()), 1),
            "leave_waiting": len([r for r in leave if r["status"] == "SUBMITTED"]),
        },
    }


# ── the allocation engine ────────────────────────────────────────────────────
@router.get("/allocate/{shift_instance_id}")
def propose_allocation(shift_instance_id: int, request: Request,
                       db: Session = Depends(get_minehub_db)) -> dict:
    """What the engine would do with this shift, and why.

    A read. Nothing is written, nothing is reserved, and asking twice gives the
    same answer unless something underneath has changed.
    """
    _require(request, VIEW, "see the roster")
    result = deployer.propose(db, shift_instance_id)
    if not result.get("found"):
        raise HTTPException(404, "That shift no longer exists.")
    return result


@router.post("/allocate/{shift_instance_id}")
def accept_allocation(shift_instance_id: int, request: Request, body: dict = Body(...),
                      db: Session = Depends(get_minehub_db)) -> dict:
    """Turn accepted proposals into deployments.

    Each line goes through the same readiness check as a hand-made deployment,
    against the state at this moment rather than the state when the proposal was
    generated — a page open since six o'clock is not evidence about half past
    seven. Anything that has since become blocked is reported back, unwritten.
    """
    _require(request, DEPLOY, "deploy machines")

    pairs = body.get("pairs") or []
    if not pairs:
        raise HTTPException(400, "Nothing was accepted.")

    deployed, refused = [], []
    for pair in pairs:
        asset_id, operator_id = pair.get("asset_id"), pair.get("operator_id")
        if not asset_id or not operator_id:
            continue

        check = readiness.deployment_readiness(db, asset_id, operator_id, shift_instance_id)
        if check.status == "BLOCKED":
            refused.append({"asset_id": asset_id, "operator_id": operator_id,
                            "blockers": check.blockers})
            continue

        row = db.execute(text("""
            INSERT INTO deployment (deployment_ref, shift_instance_id, asset_id, operator_id,
                                    status, readiness_at_start, created_by)
            VALUES (next_deployment_ref(), :s, :a, :o, 'READY',
                    CAST(:check AS jsonb), :by)
            RETURNING deployment_id, deployment_ref
        """), {"s": shift_instance_id, "a": asset_id, "o": operator_id,
               "check": json.dumps({"status": check.status, "blockers": check.blockers,
                                    "warnings": check.warnings,
                                    "source": "ALLOCATION_ENGINE"}, default=str),
               "by": _actor(request)}).mappings().first()

        deployed.append({"asset_id": asset_id, "operator_id": operator_id,
                         "deployment_ref": row["deployment_ref"],
                         "warnings": check.warnings})

    _event(db, request, "ALLOCATION_ACCEPTED",
           payload={"shift_instance_id": shift_instance_id,
                    "deployed": len(deployed), "refused": len(refused),
                    "engine": True})
    db.commit()
    return {"ok": True, "deployed": deployed, "refused": refused,
            "message": (f"{len(deployed)} deployed"
                        + (f", {len(refused)} refused because something changed"
                           if refused else "."))}


# ── PUTTING A BAL EMPLOYEE ON THE ROSTER ─────────────────────────────────────
#
# Everything above hangs off `operator`. That register was built for the people
# who drive the machines -- 243 of them on contract -- and for a long time it
# held exactly one company employee. So the mine's own staff, the Mine Foremen
# and Mining Mates and Asst Managers who actually run the shifts, could not be
# put on a roster at all: there was nothing to hang a roster day from.
#
# They are not missing from the platform. 192 of them sit in `party` with their
# employment on file. What they lacked was the one row that makes a person
# placeable, and the only way to create it was to run an import script.
#
# These two endpoints are that script made ordinary: search the company's
# employee master, and put somebody on the roster.
#
# THE EMPLOYEE NUMBER IS THE IDENTITY, NOT THE NAME. 242 people already carry
# their SAP number in party_identity, and that is what is matched on. Matching
# on spelling was tried and was wrong: 'RANA BIKASH SINGH' on the shift sheet
# is only 80% like 'RANA VIKASH KUMAR SINGH' in SAP, far below any threshold
# worth trusting, yet they are one man and he was already on file. A name-led
# version would have created a second Rana and split his roster across the two.

# MOVED OFF MySQL ON 7 DECEMBER 2026: the master is now balcorpdb.v_employee_master
# on Postgres, not MySQL's sap_employee_details_new. Every id on _new is in the
# view, 34 more people besides, and 68 designations and names on _new had gone
# stale. Searching a stale master is how somebody gets added to the roster
# under a job they were promoted out of.
#
# The view rather than the SAP table beneath it: it COALESCEs HR's corrections
# in balcorpdb.employee_manual_details over the SAP feed, so the name a person
# typed wins over the name a sync typed.
#
# EMP_TYPE IS NOT THE EMPLOYMENT FLAG. The view carries an emp_type column that
# looks like exactly what _employment_of() below is working out the hard way.
# It is not: emp_type reads 'Permanent' for 199 of the 210 people whose
# designation is CLL. Contract labour would be filed as permanent staff. The
# designation stays the source.
#
# The columns are lower case in Postgres and are aliased back to the SAP
# spelling, so everything downstream still reads r["EMPID"].
SAP_STAFF_SQL = """
    SELECT empid AS "EMPID", empname AS "EMPNAME",
           department AS "EMPDEPT", designation AS "EMPDESG"
      FROM balcorpdb.v_employee_master
     WHERE (:q = '' OR UPPER(empname) LIKE :like OR empid LIKE :like)
     ORDER BY empname
     LIMIT 60
"""


def _employment_of(designation: str | None) -> str:
    """What the company says somebody is, rather than assuming staff.

    'CLL' is contract labour -- on the books, not permanent. Writing PERMANENT
    against one of them would put a fact in the registry that payroll
    contradicts.
    """
    d = (designation or "").strip().upper()
    if d == "CLL":
        return "CONTRACT"
    if "TRAINEE" in d:
        return "TRAINEE"
    return "PERMANENT"


@router.get("/employees/search")
def search_employees(request: Request,
                     q: str = Query("", max_length=60),
                     db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Company employees, each saying whether the roster can already place them.

    Read from the SAP master rather than from our own registry on purpose: the
    point is to find somebody who is NOT yet here.
    """
    _require(request, MANAGE, "manage the roster")
    term = (q or "").strip().upper()
    rows = db.execute(text(SAP_STAFF_SQL),
                       {"q": term, "like": f"%{term}%"}).mappings().all()
    if not rows:
        return []

    codes = [str(r["EMPID"]).lstrip("0") for r in rows]
    known = {str(r["external_code"]).lstrip("0"): r for r in db.execute(text("""
        SELECT i.external_code, i.party_id,
               (SELECT operator_id FROM operator o
                 WHERE o.party_id = i.party_id LIMIT 1) AS operator_id
          FROM party_identity i
         WHERE i.system = 'SAP' AND i.external_code = ANY(:codes)
    """), {"codes": codes}).mappings()}

    out = []
    for r in rows:
        code = str(r["EMPID"]).lstrip("0")
        hit = known.get(code)
        out.append({
            "emp_id": r["EMPID"], "name": (r["EMPNAME"] or "").strip(),
            "department": (r["EMPDEPT"] or "").strip() or None,
            "designation": (r["EMPDESG"] or "").strip() or None,
            "employment": _employment_of(r["EMPDESG"]),
            "party_id": hit["party_id"] if hit else None,
            "operator_id": hit["operator_id"] if hit else None,
            # The only thing the screen needs to decide what to offer.
            "state": ("ON_ROSTER" if hit and hit["operator_id"]
                      else "KNOWN" if hit else "NEW"),
        })
    return out


@router.post("/employees")
def add_employees(request: Request, body: dict = Body(...),
                  db: Session = Depends(get_minehub_db)) -> dict:
    """Make these company employees placeable on the roster.

    Idempotent, and keyed on the employee number throughout: running it twice
    adds nobody twice, and somebody already on file is reused rather than
    duplicated.
    """
    _require(request, MANAGE, "manage the roster")
    emp_ids = [str(e).strip() for e in (body.get("emp_ids") or []) if str(e).strip()]
    if not emp_ids:
        raise HTTPException(400, "No employee was selected.")
    plant_id = body.get("plant_id") or 1

    codes = [e.lstrip("0") for e in emp_ids]
    rows = {str(r["EMPID"]).lstrip("0"): r for r in db.execute(text("""
        SELECT empid AS "EMPID", empname AS "EMPNAME",
               department AS "EMPDEPT", designation AS "EMPDESG"
          FROM balcorpdb.v_employee_master
    """)).mappings() if str(r["EMPID"]).lstrip("0") in codes}
    missing = [c for c in codes if c not in rows]
    if missing:
        raise HTTPException(400,
            f"No employee in the company master has the number "
            f"{', '.join(missing)}.")

    added, reused, already = [], [], []
    actor = _actor(request)
    for code in codes:
        r = rows[code]
        name = (r["EMPNAME"] or "").strip()

        party_id = db.execute(text("""
            SELECT party_id FROM party_identity
             WHERE system = 'SAP' AND external_code = :c LIMIT 1
        """), {"c": code}).scalar()

        if party_id:
            reused.append(name)
        else:
            party_id = db.execute(text("""
                INSERT INTO party (party_type, legal_name, display_name,
                                   status, created_by)
                VALUES ('PERSON', :n, :n, 'ACTIVE', :by)
                RETURNING party_id
            """), {"n": name, "by": actor}).scalar()
            db.execute(text("""
                INSERT INTO party_identity (party_id, system, external_code,
                        is_primary, valid_from, created_by)
                VALUES (:p, 'SAP', :c, TRUE, CURRENT_DATE, :by)
            """), {"p": party_id, "c": code, "by": actor})
            db.execute(text("""
                INSERT INTO party_employment (party_id, employer_party_id,
                        designation, employment_type, valid_from, created_by)
                VALUES (:p, 1, :d, :et, CURRENT_DATE, :by)
            """), {"p": party_id, "d": (r["EMPDESG"] or "").strip() or None,
                   "et": _employment_of(r["EMPDESG"]), "by": actor})
            added.append(name)

        # A person with no display name renders as an empty row in every
        # picker on this screen, so it is filled rather than left to each query
        # to remember a COALESCE.
        db.execute(text("""
            UPDATE party SET display_name = COALESCE(display_name, legal_name)
             WHERE party_id = :p AND display_name IS NULL
        """), {"p": party_id})

        op = db.execute(text(
            "SELECT operator_id FROM operator WHERE party_id = :p LIMIT 1"),
            {"p": party_id}).scalar()
        if op:
            already.append(name)
            continue

        et = _employment_of(r["EMPDESG"])
        op = db.execute(text("""
            INSERT INTO operator (party_id, employer_party_id, employment_type,
                    plant_id, designation, profile_status, approval_status,
                    created_by)
            VALUES (:p, 1, :et, :pl, :d, 'ACTIVE', 'APPROVED', :by)
            RETURNING operator_id
        """), {"p": party_id, "et": "OWN" if et == "PERMANENT" else et,
               "pl": plant_id, "d": (r["EMPDESG"] or "").strip() or None,
               "by": actor}).scalar()
        _event(db, request, "ROSTER_PERSON_ADDED", party_id=party_id,
               payload={"operator_id": op, "emp_id": r["EMPID"], "name": name,
                        "designation": r["EMPDESG"], "source": "SAP"})

    db.commit()
    return {"ok": True, "added": added, "reused": reused,
            "already_on_roster": already,
            "message": (f"{len(added) + len(reused) - len(already)} "
                        f"can now be put on the roster.")}
