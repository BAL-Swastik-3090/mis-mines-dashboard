"""MineHub platform API — master registry.

Superadmin only; the gate is the "/api/minehub" rule in main.py, so every route
added to this router is protected by default rather than by remembering to
protect it.

Two registers are exposed here, and they are the ones everything else waits on:

  * Equipment — the mine has no authoritative fleet list today. Four partial
    lists exist, none complete.
  * Identity  — telematics calls a machine MAN18, the handover register calls it
    MAN-18, and no query joins them. Two alias rows fix that permanently.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from fastapi import (APIRouter, Body, Depends, File, HTTPException, Query,
                     Request, UploadFile)
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import bindparam, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db, test_connection
from app.services import people, predeployment, stages
from app.services import equipment_availability as equipment_availability_svc
from app.services import compliance_digest as compliance_digest_svc
from app.services.telematics_match import Candidate, suggest

router = APIRouter(prefix="/api/minehub", tags=["MineHub"])

IDENTITY_SYSTEMS = ("TELEMATICS", "HOTO", "WEIGHBRIDGE", "RFID", "SAP", "SECURITY", "LEGACY")
DOCUMENT_TYPES = ("INSURANCE", "FITNESS", "PUC", "ROAD_TAX", "PERMIT", "NATIONAL_PERMIT",
                  "STATUTORY_INSPECTION", "EXPLOSIVE_LICENCE", "POLLUTION_NOC", "OTHER")
SCHEDULE_TYPES = ("PREVENTIVE", "SERVICE", "OIL_CHANGE", "INSPECTION", "OVERHAUL",
                  "TYRE_ROTATION", "OTHER")

# Fields written straight from the registration form. Listed once so create and
# update cannot drift apart — the commonest way a form quietly stops saving a
# field someone added to only one of them.
ASSET_FIELDS = (
    "fleet_code", "nickname", "registration_no", "asset_type_id", "make", "model",
    "year_of_make", "chassis_no", "engine_no", "capacity", "capacity_uom",
    "plant_id", "ownership", "owner_party_id", "supplier_party_id",
    "sap_equipment_no", "contract_no", "service_po_no", "po_valid_from", "po_valid_to",
    "purchase_date", "purchase_cost", "hire_rate", "hire_rate_uom",
    "rated_output_per_hr", "rated_fuel_lph", "fuel_type", "propulsion", "tank_capacity_l",
    # What the machine may carry, as against `capacity`, which is what its
    # engine produces. Both are "capacity" in English and they are not the same
    # number: a tipper rated 320 HP carries 25 tonnes. Without this on the form
    # there was nowhere to put the load, so people typed the horsepower into
    # `capacity` and the weighbridge's overload check — which reads this column
    # — could never fire.
    "payload_capacity_kg",
    "battery_kwh", "range_km", "charging_type", "charge_time_hrs",
    "reading_uom", "current_reading", "reading_as_on",
    "home_location_id", "org_unit_id", "commissioned_on", "status",
    "tyre_count", "seating_capacity", "remarks",
)
NUMERIC_FIELDS = {"year_of_make", "capacity", "purchase_cost", "hire_rate",
                  "rated_output_per_hr", "rated_fuel_lph", "tank_capacity_l",
                  "battery_kwh", "range_km", "charge_time_hrs", "current_reading",
                  "tyre_count", "seating_capacity", "asset_type_id", "payload_capacity_kg",
                  "owner_party_id", "supplier_party_id", "home_location_id", "org_unit_id"}
ASSET_STATUS = ("ACTIVE", "MAINTENANCE", "STANDBY", "IDLE", "DISPOSED")
LOCATION_TYPES = ("SITE", "PIT", "BENCH", "PLANT", "WORKSHOP",
                  "STOCKYARD", "WEIGHBRIDGE", "STORE", "OFFICE")
OWNERSHIP = ("OWN", "HIRED")


APPROVE_PERMISSION = "platform.registry.approve"
MANAGE_PERMISSION = "platform.registry.manage"


def _require_manage(request: Request, what: str) -> None:
    """Reading the register and changing it are different rights.

    The whole router already sits behind platform.registry.view, so this is the
    second gate rather than the only one — it stops a reader attaching or
    deleting files on a machine they can otherwise only look at.
    """
    if MANAGE_PERMISSION not in (getattr(request.state, "permissions", None) or set()):
        raise HTTPException(403, f"You do not have permission to {what}. "
                                 "An Access Manager can add it to your role.")


# Migration 036 created this because scrapping is the one stage that cannot be
# undone by putting the machine back to work. Nothing ever checked it, so until
# now anybody who could mark a machine Standby could write it off.
DISPOSE_PERMISSION = "platform.asset.dispose"


def _require_dispose(request: Request, stage: str) -> None:
    if DISPOSE_PERMISSION not in (getattr(request.state, "permissions", None) or set()):
        raise HTTPException(
            403, f"Writing a machine off as {stage.lower()} is a separate "
                 "right from moving it between stages, because it is the one "
                 "stage it cannot come back from. An Access Manager can add it "
                 "to your role.")


TERMINAL_STAGES = ("SCRAPPED", "DISPOSED")

STAGE_REASON_PERMISSION = "platform.asset.stage_reason"


def _require_stage_reason(request: Request) -> None:
    if STAGE_REASON_PERMISSION not in (getattr(request.state, "permissions", None) or set()):
        raise HTTPException(403, "You do not have permission to edit the stage "
                                 "reasons. An Access Manager can add it to "
                                 "your role.")


def _stage_move(db: Session, request: Request, asset_id: int,
                before, body: dict) -> dict:
    """Check a stage change before anything is written, and return what to write.

    Everything here refuses rather than corrects. A stage change is the record
    of a decision, and a date quietly moved to today is the failure this whole
    change exists to end.
    """
    stage = body.get("status")
    reason = (body.get("stage_reason") or "").strip() or None
    code = (body.get("stage_reason_code") or "").strip() or None

    # Read from the stage list, not from a tuple in this file. TERMINAL_STAGES
    # named SCRAPPED and DISPOSED, so the "Needs the write-off right" switch
    # was decorative on every stage the mine adds itself: De-hired carries it
    # and would have let anybody write a hired machine off the books.
    here = db.execute(text(
        "SELECT label, needs_dispose_right, expects_return FROM asset_stage "
        "WHERE code = :c"), {"c": stage}).mappings().first()
    if here["needs_dispose_right"] if here else (stage in TERMINAL_STAGES):
        _require_dispose(request, stage)

    # The date it actually happened, which is usually not today. Left out, it
    # still means today -- an older client keeps working and says the same
    # thing it always said.
    raw = (body.get("stage_started_on") or "").strip() or None
    started = _as_date(raw, "the date the stage changed") if raw else date.today()
    if started > date.today():
        raise HTTPException(400, "A machine cannot have changed stage in the "
                                 "future. Give the date it actually happened.")

    # The stage it is leaving sets the floor: a new stage cannot begin before
    # the one it replaces did, or the register would hold a stage of negative
    # length and every day-count over it would be wrong.
    prev = db.execute(text(
        "SELECT stage, started_on FROM asset_lifecycle "
        "WHERE asset_id = :a AND ended_on IS NULL"), {"a": asset_id}).mappings().first()
    if prev and started < prev["started_on"]:
        raise HTTPException(400, (
            f"This machine has been {str(prev['stage']).lower().replace('_', ' ')} "
            f"since {prev['started_on'].strftime('%d %b %Y')}, so it cannot have "
            f"changed stage on {started.strftime('%d %b %Y')}. Correct that "
            "stage first if the earlier date is the wrong one."))

    expected = None
    raw_exp = (body.get("stage_expected_back_on") or "").strip() or None
    if raw_exp:
        expected = _as_date(raw_exp, "the date it is expected back")
        if expected < started:
            raise HTTPException(400, "A machine cannot be expected back before "
                                     "it left.")
        # Likewise: whether a stage expects the machine back is a switch on
        # the stage, not a list of three codes written here.
        comes_back = (here["expects_return"] if here
                      else stage not in TERMINAL_STAGES and stage != "CANNIBALISED")
        if not comes_back:
            raise HTTPException(400, (
                f"{here['label'] if here else stage.title()} means the machine "
                "is not coming back, so it cannot carry a return date."))

    if code:
        ok = db.execute(text(
            "SELECT 1 FROM asset_stage_reason "
            "WHERE stage = :s AND lower(btrim(code)) = lower(btrim(:c)) "
            "  AND is_active"), {"s": stage, "c": code}).first()
        if not ok:
            raise HTTPException(400, f"\"{code}\" is not a reason this stage "
                                     "offers. Pick one from the list, or add it "
                                     "to the reason list first.")

    # A reason picked from the list is an answer to "why". When nothing was
    # typed, its wording is kept as the sentence, so the stage still says why
    # in words and not only as a code.
    if not reason and code:
        reason = db.execute(text(
            "SELECT label FROM asset_stage_reason "
            "WHERE stage = :s AND lower(btrim(code)) = lower(btrim(:c))"),
            {"s": stage, "c": code}).scalar() or None

    return {"stage": stage, "started_on": started, "reason": reason,
            "reason_code": code, "expected_back_on": expected,
            "meter_reading": _as_num(body.get("stage_meter_reading")),
            "amount": _as_num(body.get("stage_amount")),
            "reference": (body.get("stage_reference") or "").strip() or None}


def _as_date(value, what: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise HTTPException(400, f"{what} is not a date I can read. "
                                 "Use the date picker.")


def _as_num(value):
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _may_approve(request: Request) -> bool:
    return APPROVE_PERMISSION in (getattr(request.state, "permissions", None) or set())


def _require_approver(request: Request) -> None:
    """Deciding what goes on the register is a separate responsibility from
    filling it in, and the mine grants it from the Access Control screen."""
    if not _may_approve(request):
        raise HTTPException(
            403, "You do not have permission to approve register entries. "
                 "An Access Manager can add it to your role.")


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


def _activity(db, request: Request, event_type: str, *, asset_id: int | None = None,
              payload: dict | None = None) -> None:
    """Record a platform action in the event log.

    Registering a machine is day-to-day work done by users, so it belongs in the
    same append-only log as every other operational fact rather than in a
    separate admin audit. occurred_at and recorded_at are both now because the
    action happened as it was recorded — a distinction that matters for events
    captured from the field, which arrive later than they occurred.
    """
    db.execute(text("""
        INSERT INTO event (event_type, occurred_at, recorded_at, source,
                           asset_id, payload, recorded_by)
        VALUES (:t, now(), now(), 'WEB', :asset, CAST(:payload AS jsonb), :by)
    """), {"t": event_type, "asset": asset_id,
           "payload": json.dumps(payload or {}), "by": _actor(request)})


def _clean(body: dict) -> dict:
    """Form values into database values.

    A browser form sends "" for an untouched field, and "" is not a number, a
    date or a foreign key — it is the absence of one. Writing it straight
    through is how a registration form ends up failing on a field nobody filled.
    """
    out: dict = {}
    for key in ASSET_FIELDS:
        if key not in body:
            continue
        v = body[key]
        if isinstance(v, str):
            v = v.strip()
        if v == "" or v is None:
            out[key] = None
            continue
        if key in NUMERIC_FIELDS:
            try:
                out[key] = float(v) if not str(v).isdigit() else int(v)
            except (TypeError, ValueError):
                raise HTTPException(400, f"'{key}' must be a number.")
        else:
            out[key] = v
    return out


def _next_due(sched: dict, current_reading: float | None) -> tuple:
    """When a schedule next falls due, on usage and on the calendar.

    Computed on save so 'what is due' stays a plain query instead of arithmetic
    repeated in every screen that asks.
    """
    from datetime import date, timedelta
    uom = sched.get("interval_uom")
    val = sched.get("interval_value")
    next_reading = next_date = None
    if val:
        val = float(val)
        if uom in ("HOURS", "KM"):
            base = sched.get("last_done_reading")
            base = float(base) if base not in (None, "") else (current_reading or 0)
            next_reading = base + val
        elif uom in ("DAYS", "MONTHS"):
            last = sched.get("last_done_on")
            base = date.fromisoformat(last) if last else date.today()
            next_date = base + timedelta(days=val if uom == "DAYS" else val * 30)
    return next_reading, next_date


# ---------------------------------------------------------------- platform
@router.get("/health")
def health() -> dict:
    """Platform database state — connectivity and which migrations have run."""
    return {"minehub": test_connection()}


@router.get("/me")
def whoami(request: Request) -> dict:
    """What this user may do here, so the screen offers only what will work.

    The check still happens on every write; this exists so the approve button is
    absent rather than present and refused.
    """
    return {"emp_id": _actor(request), "may_approve": _may_approve(request)}


@router.get("/summary")
def summary(db: Session = Depends(get_minehub_db)) -> dict:
    """Registry counts, for the landing screen."""
    row = db.execute(text("""
        SELECT (SELECT count(*) FROM asset)                          AS assets,
               (SELECT count(*) FROM asset WHERE status='ACTIVE')    AS assets_active,
               (SELECT count(*) FROM asset_identity)                 AS aliases,
               (SELECT count(*) FROM asset_type)                     AS asset_types,
               (SELECT count(*) FROM party WHERE party_type='PERSON') AS people,
               (SELECT count(*) FROM party WHERE party_type='ORGANISATION') AS organisations,
               (SELECT count(*) FROM location)                       AS locations,
               (SELECT count(*) FROM material)                       AS materials,
               (SELECT count(*) FROM competency)                     AS competencies,
               (SELECT count(*) FROM event)                          AS events
    """)).mappings().first()
    return dict(row)


# ------------------------------------------------------------- asset types
@router.get("/asset-types")
def list_asset_types(db: Session = Depends(get_minehub_db)) -> list[dict]:
    rows = db.execute(text("""
        SELECT t.asset_type_id, t.code, t.name, t.category,
               t.rated_output_per_hr, t.rated_output_uom, t.rated_fuel_lph,
               t.standard_crew, t.status,
               (SELECT count(*) FROM asset a WHERE a.asset_type_id = t.asset_type_id) AS asset_count
        FROM asset_type t
        WHERE t.status = 'ACTIVE'
        ORDER BY t.name
    """)).mappings().all()
    return [dict(r) for r in rows]


@router.put("/asset-types/{asset_type_id}")
def update_asset_type(asset_type_id: int, request: Request, body: dict = Body(...),
                      db: Session = Depends(get_minehub_db)) -> dict:
    """Set the rated capacities — the ideal operating model.

    These numbers set every capacity-gap figure the platform reports, which is
    why they are left NULL until someone deliberately enters them rather than
    seeded with a guess that would quietly become fact.
    """
    fields, params = [], {"id": asset_type_id, "by": _actor(request)}
    for key in ("rated_output_per_hr", "rated_output_uom", "rated_fuel_lph", "standard_crew"):
        if key in body:
            fields.append(f"{key} = :{key}")
            params[key] = body[key]
    if not fields:
        raise HTTPException(400, "Nothing to update.")

    res = db.execute(text(
        f"UPDATE asset_type SET {', '.join(fields)} WHERE asset_type_id = :id"), params)
    if res.rowcount == 0:
        raise HTTPException(404, "Asset type not found.")
    db.commit()
    return {"ok": True, "asset_type_id": asset_type_id}


# ------------------------------------------------------------------ assets
@router.get("/assets")
def list_assets(q: str = Query(""), status: str = Query(""),
                asset_type_id: int | None = Query(None),
                propulsion: str = Query(""),
                tag: str = Query(""),
                db: Session = Depends(get_minehub_db)) -> list[dict]:
    where, params = ["1=1"], {}
    if q.strip():
        where.append("(a.fleet_code ILIKE :q OR a.registration_no ILIKE :q "
                     "OR a.make ILIKE :q OR a.model ILIKE :q OR a.asset_ref ILIKE :q "
                     "OR a.nickname ILIKE :q)")
        params["q"] = f"%{q.strip()}%"
    if status:
        where.append("a.status = :status")
        params["status"] = status
    if asset_type_id:
        where.append("a.asset_type_id = :atid")
        params["atid"] = asset_type_id
    if propulsion:
        # HYBRID answers to both sides of the question. A fleet report that
        # counts it as neither is a report whose columns do not add up.
        if propulsion.upper() == "EV":
            where.append("a.propulsion IN ('EV', 'HYBRID')")
        elif propulsion.upper() == "NON_EV":
            where.append("(a.propulsion IN ('NON_EV', 'HYBRID') OR a.propulsion IS NULL)")
        else:
            where.append("a.propulsion = :prop")
            params["prop"] = propulsion.upper()
    if tag.strip():
        # Several labels narrow rather than widen: somebody asking for NEW and
        # CRUSHER wants the new machines that carry a crusher, not every new
        # machine plus every crusher. Widening is what a filter that returns
        # more rows than you started with feels like, and nobody means it.
        codes = sorted({t.strip().upper() for t in tag.split(",") if t.strip()})
        if codes:
            where.append("""a.asset_id IN (
                SELECT l.asset_id FROM asset_tag_link l
                  JOIN asset_tag g ON g.asset_tag_id = l.asset_tag_id
                 WHERE g.code = ANY(:tagcodes)
                 GROUP BY l.asset_id
                HAVING count(DISTINCT g.code) = :tagn)""")
            params["tagcodes"] = codes
            params["tagn"] = len(codes)

    rows = db.execute(text(f"""
        SELECT a.asset_id, a.asset_ref, a.fleet_code, a.registration_no, a.make, a.model,
               pl.code AS plant_code, pl.name AS plant, ou.name AS department,
               a.capacity, a.capacity_uom, a.ownership, a.status,
               a.rated_output_per_hr, a.rated_fuel_lph, a.commissioned_on,
               a.fuel_type, a.propulsion,
               a.nickname, a.version, a.approval_status,
               -- When this machine was last touched, and by whom. A register
               -- that cannot say how stale a row is asks people to trust every
               -- row equally, and a tipper last edited in 2019 does not deserve
               -- the same confidence as one edited this morning.
               a.updated_at, a.created_at,
               COALESCE(
                   (SELECT r.changed_by FROM asset_revision r
                     WHERE r.asset_id = a.asset_id
                     ORDER BY r.changed_at DESC LIMIT 1),
                   a.created_by)                                  AS last_changed_by,
               t.asset_type_id, t.name AS asset_type, t.category,
               o.display_name AS owner,
               COALESCE(ident.alias_count, 0) AS alias_count,
               ident.alias_systems,
               COALESCE(tg.tags, '[]'::json) AS tags
        FROM asset a
        -- LEFT, because a draft is allowed to have no equipment type yet. An
        -- inner join dropped exactly the rows someone still has to finish, so
        -- they could not be reopened or discarded — invisible but occupying
        -- their fleet code.
        LEFT JOIN asset_type t ON t.asset_type_id = a.asset_type_id
        LEFT JOIN party o ON o.party_id = a.owner_party_id
        LEFT JOIN plant pl ON pl.plant_id = a.plant_id
        LEFT JOIN org_unit ou ON ou.org_unit_id = a.org_unit_id
        -- Grouped once rather than two correlated subqueries per row: over a
        -- tunnel that difference was two and a half seconds on eleven machines,
        -- and it grows with the fleet.
        LEFT JOIN (
            SELECT asset_id, count(*) AS alias_count,
                   string_agg(system, ',' ORDER BY system) AS alias_systems
            FROM asset_identity GROUP BY asset_id
        ) ident ON ident.asset_id = a.asset_id
        -- Aggregated here for the same reason the aliases are: one grouped
        -- join for the page, not a query per row. Retired labels come too —
        -- a machine does not stop carrying a label because the mine stopped
        -- offering it to new ones, and silently dropping it would be the
        -- register quietly editing history.
        LEFT JOIN (
            SELECT l.asset_id,
                   json_agg(json_build_object(
                       'code', g.code, 'label', g.label, 'tone', g.tone,
                       'is_active', g.is_active)
                       ORDER BY g.label) AS tags
              FROM asset_tag_link l
              JOIN asset_tag g ON g.asset_tag_id = l.asset_tag_id
             GROUP BY l.asset_id
        ) tg ON tg.asset_id = a.asset_id
        WHERE {' AND '.join(where)}
        ORDER BY a.fleet_code
    """), params).mappings().all()

    # The id is what makes the trail reliable; the name is what makes anybody
    # read it. "changed by 3101" is a row nobody recognises, so nobody checks
    # it. One batched lookup for the whole page, cached for five minutes, and
    # an id that has no name — IMPORT, or a leaver — simply keeps the id.
    names = people.names_for(db, [r["last_changed_by"] for r in rows])
    return [{**dict(r), "last_changed_name": names.get(r["last_changed_by"])}
            for r in rows]


@router.post("/assets")
def create_asset(request: Request, body: dict = Body(...),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """Register a machine, with its documents, schedules and system names.

    Everything arrives in one call and is written in one transaction. A machine
    saved without its insurance expiry, because a second request failed, is a
    machine nobody knows is uninsured.
    """
    data = _clean(body)

    # A draft is someone's working note, so nothing here is required. What a
    # machine must have is checked when it is submitted for approval, which is
    # the point at which other people start relying on it. Refusing to save an
    # incomplete draft only means the person who walked out to read the chassis
    # plate comes back to an empty form.
    fleet_code = (data.get("fleet_code") or "").strip()

    ownership = (data.get("ownership") or "OWN").upper()
    if ownership not in OWNERSHIP:
        raise HTTPException(400, f"Ownership must be one of {OWNERSHIP}.")
    data["ownership"] = ownership
    data.setdefault("status", "ACTIVE")
    if not data.get("plant_id"):
        # Almost every machine registered here is Kaliapani's, and a field that
        # is right by default should not be left empty by default.
        data["plant_id"] = db.execute(text(
            "SELECT plant_id FROM plant WHERE is_default LIMIT 1")).scalar()

    if fleet_code and db.execute(
            text("SELECT 1 FROM asset WHERE fleet_code = :c"), {"c": fleet_code}).first():
        raise HTTPException(409, f"Fleet code '{fleet_code}' is already registered.")

    # The column is unique and cannot be empty, so an unnamed draft gets a
    # placeholder it is easy to recognise and impossible to submit.
    placeholder = not fleet_code
    if placeholder:
        data["fleet_code"] = f"DRAFT-{uuid4().hex[:8]}"

    cols = list(data.keys())
    placeholders = ", ".join(":" + c for c in cols)
    created = db.execute(text(
        f"INSERT INTO asset ({', '.join(cols)}, created_by, asset_ref) "
        f"VALUES ({placeholders}, :by, next_asset_ref()) RETURNING asset_id, asset_ref"
    ), {**data, "by": _actor(request)}).mappings().first()
    asset_id, asset_ref = created["asset_id"], created["asset_ref"]

    if placeholder:
        # Now that the row has an id, name it after that instead: DRAFT-7 is
        # something a person can say out loud.
        fleet_code = f"DRAFT-{asset_id}"
        db.execute(text("UPDATE asset SET fleet_code = :c WHERE asset_id = :i"),
                   {"c": fleet_code, "i": asset_id})
        data["fleet_code"] = fleet_code

    _save_children(db, request, asset_id, body, data.get("current_reading"))

    _revise(db, request, asset_id, 1, "CREATED",
            {k: {"from": None, "to": _jsonable(v)} for k, v in data.items() if v is not None},
            remarks="Registered")
    _activity(db, request, "ASSET_REGISTERED", asset_id=asset_id,
              payload={"asset_ref": asset_ref,
                       "fleet_code": fleet_code, "nickname": data.get("nickname"),
                       "ownership": ownership,
                       "documents": len(body.get("documents") or []),
                       "schedules": len(body.get("schedules") or [])})
    db.commit()
    return {"ok": True, "asset_id": asset_id, "fleet_code": fleet_code, "asset_ref": asset_ref}


def _save_children(db, request: Request, asset_id: int, body: dict,
                   current_reading) -> None:
    """Documents, maintenance schedules and system identities for one machine."""
    actor = _actor(request)

    for doc in body.get("documents") or []:
        dtype = (doc.get("document_type") or "").upper()
        if dtype not in DOCUMENT_TYPES:
            raise HTTPException(400, f"Unknown document type '{dtype}'.")
        # A row with nothing in it is the form's empty slot, not a document.
        if not any(doc.get(k) for k in ("document_no", "valid_upto", "provider", "amount")):
            continue
        db.execute(text(
            "INSERT INTO asset_compliance (asset_id, document_type, document_no, provider, "
            "issuing_authority, amount, valid_from, valid_upto, reminder_days, remarks, created_by) "
            "VALUES (:a, :t, :no, :prov, :auth, :amt, :vf, :vu, :rem, :note, :by)"
        ), {"a": asset_id, "t": dtype, "no": doc.get("document_no") or None,
            "prov": doc.get("provider") or None,
            "auth": doc.get("issuing_authority") or None,
            "amt": doc.get("amount") or None,
            "vf": doc.get("valid_from") or None, "vu": doc.get("valid_upto") or None,
            "rem": doc.get("reminder_days") or 30,
            "note": doc.get("remarks") or None, "by": actor})

    for sch in body.get("schedules") or []:
        stype = (sch.get("schedule_type") or "").upper()
        if stype not in SCHEDULE_TYPES:
            raise HTTPException(400, f"Unknown schedule type '{stype}'.")
        if not sch.get("name") and not sch.get("interval_value"):
            continue
        next_reading, next_date = _next_due(sch, current_reading)
        db.execute(text(
            "INSERT INTO asset_maintenance_schedule "
            "(asset_id, schedule_type, name, interval_value, interval_uom, "
            " last_done_on, last_done_reading, next_due_on, next_due_reading, remarks, created_by) "
            "VALUES (:a, :t, :n, :iv, :iu, :ld, :lr, :nd, :nr, :rm, :by)"
        ), {"a": asset_id, "t": stype,
            "n": sch.get("name") or stype.replace("_", " ").title(),
            "iv": sch.get("interval_value") or None,
            "iu": sch.get("interval_uom") or None,
            "ld": sch.get("last_done_on") or None,
            "lr": sch.get("last_done_reading") or None,
            "nd": next_date, "nr": next_reading,
            "rm": sch.get("remarks") or None, "by": actor})

    for ident in body.get("identities") or []:
        system = (ident.get("system") or "").upper()
        code = (ident.get("external_code") or "").strip()
        if not code:
            continue
        if system not in IDENTITY_SYSTEMS:
            raise HTTPException(400, f"Unknown system '{system}'.")
        clash = db.execute(text(
            "SELECT a.fleet_code FROM asset_identity i JOIN asset a ON a.asset_id = i.asset_id "
            "WHERE i.system = :s AND i.external_code = :c"
        ), {"s": system, "c": code}).first()
        if clash:
            raise HTTPException(409, f"'{code}' in {system} is already mapped to {clash[0]}.")
        db.execute(text(
            "INSERT INTO asset_identity (asset_id, system, external_code, created_by) "
            "VALUES (:a, :s, :c, :by)"
        ), {"a": asset_id, "s": system, "c": code, "by": actor})


@router.get("/assets/{asset_id}")
def get_asset(asset_id: int, db: Session = Depends(get_minehub_db)) -> dict:
    """One machine in full - everything the registration form captured."""
    row = db.execute(text(
        "SELECT a.*, t.name AS asset_type, t.category, "
        "       o.display_name AS owner, s.display_name AS supplier, "
        "       l.name AS home_location, pl.name AS plant, ou.name AS department "
        "FROM asset a "
        # LEFT, for the same reason as the register listing: a draft need not
        # have chosen an equipment type yet, and an inner join turns that draft
        # into a 404 on the only screen that could finish it.
        "LEFT JOIN asset_type t ON t.asset_type_id = a.asset_type_id "
        "LEFT JOIN party o    ON o.party_id = a.owner_party_id "
        "LEFT JOIN party s    ON s.party_id = a.supplier_party_id "
        "LEFT JOIN location l ON l.location_id = a.home_location_id "
        "LEFT JOIN plant pl   ON pl.plant_id = a.plant_id "
        "LEFT JOIN org_unit ou ON ou.org_unit_id = a.org_unit_id "
        "WHERE a.asset_id = :id"
    ), {"id": asset_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Machine not found.")

    out = dict(row)
    out["documents"] = [dict(r) for r in db.execute(text(
        "SELECT asset_compliance_id, document_type, document_no, provider, issuing_authority, "
        "       amount, valid_from, valid_upto, reminder_days, status, remarks, "
        "       (valid_upto - CURRENT_DATE) AS days_left "
        "FROM asset_compliance WHERE asset_id = :id AND superseded_at IS NULL "
        "ORDER BY valid_upto NULLS LAST"
    ), {"id": asset_id}).mappings().all()]
    # Only the papers in force. A renewed certificate's predecessor used to come
    # back here too, so the sheet showed the paper twice, and saving the old row
    # matched the current one by type and wrote last year's dates over it. The
    # earlier ones are under "Earlier certificates", which reads its own history.
    out["schedules"] = [dict(r) for r in db.execute(text(
        "SELECT schedule_id, schedule_type, name, interval_value, interval_uom, "
        "       last_done_on, last_done_reading, next_due_on, next_due_reading, status, remarks, "
        "       (next_due_on - CURRENT_DATE) AS days_left "
        "FROM asset_maintenance_schedule WHERE asset_id = :id ORDER BY next_due_on NULLS LAST"
    ), {"id": asset_id}).mappings().all()]
    out["identities"] = [dict(r) for r in db.execute(text(
        "SELECT asset_identity_id, system, external_code "
        "FROM asset_identity WHERE asset_id = :id ORDER BY system"
    ), {"id": asset_id}).mappings().all()]
    return out


@router.get("/assets/{asset_id}/history")
def asset_history(asset_id: int, db: Session = Depends(get_minehub_db)) -> dict:
    """One machine's whole story, in the order it happened.

    WHY THIS EXISTS. Every screen that lists machines eventually produces the
    same question — what has actually been going on with this one? — and until
    now the only way to answer it was to open four screens and line them up by
    eye: the register for what the machine is, the fleet board for what it is
    doing, HOTO for what the fitter found, the papers for whether it may
    legally leave the yard. Nobody does that mid-shift, so nobody asks.

    It takes an asset_id and nothing else, deliberately. It is not the
    pre-deployment sheet's endpoint even though that screen opened it first:
    the register, the fleet board and the handover list all show machines, and
    all of them should be able to open the same drawer over one.

    NOTHING HERE IS MERGED INTO A STATUS. Every availability row carries the
    source that wrote it, because the whole reason the sheet and the handover
    are kept apart is that you can see both and see where they part company. A
    single resolved "status" column would throw away the only thing in the list
    worth reading.
    """
    asset = db.execute(text("""
        SELECT a.asset_id, a.fleet_code, a.asset_ref, a.registration_no,
               a.nickname, a.make, a.model, a.year_of_make,
               a.capacity, a.capacity_uom, a.ownership, a.status,
               a.current_reading, a.reading_uom, a.reading_as_on,
               a.commissioned_on, a.sap_equipment_no, a.contract_no,
               a.po_valid_to, a.hire_rate, a.hire_rate_uom, a.remarks,
               t.name AS type_name, t.category,
               o.display_name  AS owner,
               s.display_name  AS supplier,
               l.name AS home_location, pl.name AS plant, ou.name AS department
          FROM asset a
          LEFT JOIN asset_type t ON t.asset_type_id = a.asset_type_id
          LEFT JOIN party o      ON o.party_id = a.owner_party_id
          LEFT JOIN party s      ON s.party_id = a.supplier_party_id
          LEFT JOIN location l   ON l.location_id = a.home_location_id
          LEFT JOIN plant pl     ON pl.plant_id = a.plant_id
          LEFT JOIN org_unit ou  ON ou.org_unit_id = a.org_unit_id
         WHERE a.asset_id = :id
    """), {"id": asset_id}).mappings().first()
    if not asset:
        raise HTTPException(404, "Machine not found.")

    # Every episode, open and closed, newest first — and `days` counts to now
    # for one still open, which is the number that says a breakdown has been
    # sitting there for five weeks.
    availability = [dict(r) for r in db.execute(text("""
        SELECT e.availability_event_id, e.state, e.down_kind, e.reason,
               e.remarks, e.source, e.started_at, e.ended_at, e.declared_for,
               e.recorded_by, e.released_by,
               (COALESCE(e.ended_at, now())::date - e.started_at::date) AS days
          FROM availability_event e
         WHERE e.asset_id = :id
         ORDER BY e.started_at DESC
         LIMIT 100
    """), {"id": asset_id}).mappings().all()]

    # Still-live defects first; after that, most recently raised. A closed
    # defect from March is history, an open critical one is today's problem.
    defects = [dict(r) for r in db.execute(text("""
        SELECT d.defect_id, d.defect_ref, d.severity, d.description, d.state,
               d.blocks_operation, d.item_label, d.raised_by, d.raised_at,
               d.acknowledged_at, d.rectified_at, d.rectification_note,
               d.verified_at, d.closed_at, d.target_date,
               (d.state IN ('RAISED', 'ACKNOWLEDGED', 'RECTIFIED')) AS open
          FROM hoto_defect d
         WHERE d.asset_id = :id
         ORDER BY (d.state IN ('RAISED', 'ACKNOWLEDGED', 'RECTIFIED')) DESC,
                  d.raised_at DESC
         LIMIT 50
    """), {"id": asset_id}).mappings().all()]

    handovers = [dict(r) for r in db.execute(text("""
        SELECT h.session_id, h.session_ref, h.session_type, h.status,
               h.shift_code, h.production_day, h.captured_at,
               h.meter_reading, h.meter_uom, h.fuel_level,
               h.operator_emp_id, p.display_name AS operator,
               h.blocked_reason, h.reject_reason, h.remarks
          FROM hoto_session h
          LEFT JOIN operator op ON op.operator_id = h.operator_id
          LEFT JOIN party p     ON p.party_id = op.party_id
         WHERE h.asset_id = :id
         ORDER BY h.captured_at DESC
         LIMIT 30
    """), {"id": asset_id}).mappings().all()]

    papers = [dict(r) for r in db.execute(text("""
        SELECT c.asset_compliance_id, c.document_type, c.document_no,
               c.provider, c.valid_from, c.valid_upto, c.status,
               (c.valid_upto - CURRENT_DATE) AS days_left
          FROM asset_compliance c
         WHERE c.asset_id = :id AND c.superseded_at IS NULL
         ORDER BY c.valid_upto NULLS LAST
    """), {"id": asset_id}).mappings().all()]

    activity = [dict(r) for r in db.execute(text("""
        SELECT e.event_id, e.event_type, e.occurred_at, e.recorded_by,
               e.source, e.payload
          FROM event e
         WHERE e.asset_id = :id
         ORDER BY e.occurred_at DESC
         LIMIT 50
    """), {"id": asset_id}).mappings().all()]

    return {"asset": dict(asset), "availability": availability,
            "defects": defects, "handovers": handovers,
            "papers": papers, "activity": activity}


@router.get("/alerts")
def alerts(db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Documents expiring and services falling due, worst first.

    An expired fitness certificate on a running machine is a statutory exposure,
    so this is a first-class endpoint rather than something you find by opening
    each machine in turn.

    WORST IS NOT THE SAME AS OLDEST. The old order was expired-first then by
    days_left, which put a 2019 certificate on a machine nobody is driving above
    one that ran out last week on a tipper that is plying today. A list ordered
    by how long ago something lapsed is a list ordered by how little it now
    matters, so blocks_operation leads, then whether the lapse happened on our
    watch, and only then the date.
    """
    rows = db.execute(text(
        "SELECT * FROM asset_alert WHERE severity <> 'OK' "
        "ORDER BY blocks_operation DESC, (origin = 'CURRENT') DESC, "
        "         (severity = 'EXPIRED') DESC, days_left"
    )).mappings().all()
    return [dict(r) for r in rows]


@router.get("/compliance-overview")
def compliance_overview(db: Session = Depends(get_minehub_db)) -> dict:
    """Is the fleet legal to run today, and what is missing entirely.

    TWO QUESTIONS THE ALERT LIST CANNOT ANSWER.

    The first is the only one a manager actually asks: how many machines can go
    out tomorrow. A count of documents does not answer it -- one machine with
    four expired papers is one machine stopped, not four.

    The second is the dangerous one. A machine with no fitness certificate ON
    RECORD raises no alert, because there is no row to expire, so silence reads
    as compliance. asset_paper_gap derives what each kind of machine ought to
    carry from what two thirds of its own kind already hold, which is why it
    reports fourteen tippers with no PUC and does not report a single excavator
    for having no road tax.
    """
    fleet = db.execute(text("""
        SELECT count(*) FILTER (WHERE NOT retired)                AS fleet,
               count(*) FILTER (WHERE in_operation)               AS in_operation,
               count(*) FILTER (WHERE retired)                    AS retired,
               count(*) FILTER (
                   WHERE in_operation AND asset_id IN (
                       SELECT asset_id FROM asset_alert
                        WHERE blocks_operation))                  AS blocked
          FROM asset_paper_status
    """)).mappings().one()

    gaps = db.execute(text("""
        SELECT asset_id, fleet_code, nickname, asset_type, document_type,
               machine_stage, in_operation, peers_holding_pct
          FROM asset_paper_gap
         ORDER BY in_operation DESC, asset_type, fleet_code, document_type
    """)).mappings().all()

    # Shown beside the derived expectation so the mine can settle it: three
    # insured excavators out of fourteen is either eleven uninsured machines or
    # eleven unrecorded policies, and a view should put that question to them
    # rather than quietly answer it either way.
    unsettled = db.execute(text("""
        SELECT t.name AS asset_type, n.document_type, n.machines,
               n.machines_holding, n.pct_holding
          FROM asset_paper_norm n
          JOIN asset_type t ON t.asset_type_id = n.asset_type_id
         WHERE NOT n.expected AND n.machines_holding > 0
         ORDER BY n.pct_holding DESC
    """)).mappings().all()

    return {
        "fleet": dict(fleet),
        "clear": int(fleet["in_operation"] or 0) - int(fleet["blocked"] or 0),
        "gaps": [dict(g) for g in gaps],
        "unsettled": [dict(u) for u in unsettled],
    }


# ------------------------------------------------------------- the class sheet
#: Document types that are initials, not words. Without this, every message
#: about a PUC reads "a puc", which looks like the system does not know what
#: it is talking about.
_PAPER_INITIALS = frozenset({"PUC", "NOC"})


def _paper_label(document_type: str) -> str:
    return " ".join(w if w in _PAPER_INITIALS else w.lower()
                    for w in document_type.split("_"))


@router.get("/class-papers")
def class_papers(db: Session = Depends(get_minehub_db)) -> dict:
    """What each class of machine is expected to carry, and who decided.

    THE SHEET EXISTS TO SETTLE WHAT A COUNT CANNOT.

    Every cell here already has an answer. 151 derives one from what two
    thirds of the class already hold, and that answer does real work: it is
    why fourteen tippers with no PUC are on the gap list and why no excavator
    is there for having no road tax.

    But a count cannot tell eleven uninsured excavators from eleven
    unrecorded policies — three in fourteen is below the threshold either
    way. So every cell is shown next to its source: DECLARED where the mine
    has said so, DERIVED where the number is still answering on its behalf.
    Declaring a cell is how a question comes off the derivation for good.

    THE GRID IS THE WHOLE CATALOGUE, not the five document types anybody
    currently holds. A paper nobody has filed yet is exactly the one worth
    declaring: declare it and every machine of that class shows as a gap the
    same day, instead of the first one surfacing whenever somebody happens to
    file one.

    Classes with no machines are returned too, with machines = 0. A
    declaration made before the first bus arrives is the one that is waiting
    when it does.
    """
    classes = db.execute(text("""
        SELECT t.asset_type_id, t.name, t.category,
               count(a.asset_id) FILTER (WHERE NOT s.retired)      AS machines,
               count(a.asset_id) FILTER (WHERE NOT s.retired
                                           AND s.in_operation)     AS in_operation
          FROM asset_type t
          LEFT JOIN asset a ON a.asset_type_id = t.asset_type_id
          LEFT JOIN asset_paper_status s ON s.asset_id = a.asset_id
         WHERE t.status = 'ACTIVE'
         GROUP BY t.asset_type_id, t.name, t.category
         ORDER BY machines DESC, t.name
    """)).mappings().all()

    norm = db.execute(text("""
        SELECT asset_type_id, document_type, machines, machines_holding, pct_holding
          FROM asset_paper_norm
    """)).mappings().all()

    # Read straight from the table rather than taking the view's word for it.
    # asset_paper_norm is driven by machines that exist, so a declaration
    # against a class with none would be invisible here — and that is exactly
    # the declaration somebody made deliberately, in advance.
    declarations = db.execute(text("""
        SELECT asset_type_id, document_type, requirement, reminder_days, note,
               updated_at, created_by
          FROM asset_type_document
    """)).mappings().all()

    gaps = db.execute(text("""
        SELECT asset_type_id, document_type, count(*) AS gaps,
               count(*) FILTER (WHERE in_operation) AS gaps_in_operation
          FROM asset_paper_gap
         GROUP BY asset_type_id, document_type
    """)).mappings().all()

    by_count = {(r["asset_type_id"], r["document_type"]): r for r in norm}
    by_decl = {(r["asset_type_id"], r["document_type"]): r for r in declarations}
    by_gap = {(r["asset_type_id"], r["document_type"]): r for r in gaps}

    # The catalogue first, in the order the document form offers it, then
    # anything that got filed or declared outside it — rather than dropping a
    # column because it is not on a list in the source.
    extra = ({r["document_type"] for r in norm} | {r["document_type"] for r in declarations})
    columns = list(DOCUMENT_TYPES) + sorted(extra - set(DOCUMENT_TYPES))

    out: list[dict] = []
    declared = 0
    for c in classes:
        cells = {}
        for dt in columns:
            key = (c["asset_type_id"], dt)
            n, d, g = by_count.get(key), by_decl.get(key), by_gap.get(key)
            total = int(n["machines"]) if n else int(c["machines"] or 0)
            holding = int(n["machines_holding"]) if n else 0
            # The derivation on its own, kept apart from the answer in force.
            # Once a cell is declared the view's `expected` no longer reports
            # what the fleet shows, and the sheet has to be able to say "you
            # are overriding what your own machines do".
            derived = total > 0 and holding * 3 >= total * 2
            if d:
                declared += 1
            cells[dt] = {
                "expected": (d["requirement"] == "REQUIRED") if d else derived,
                "requirement": d["requirement"] if d else None,
                "source": "DECLARED" if d else "DERIVED",
                "derived_expected": derived,
                "machines_holding": holding,
                "pct_holding": int(n["pct_holding"]) if n and n["pct_holding"] is not None else 0,
                "gaps": int(g["gaps"]) if g else 0,
                "gaps_in_operation": int(g["gaps_in_operation"]) if g else 0,
                "reminder_days": d["reminder_days"] if d else None,
                "note": d["note"] if d else None,
                "declared_by": d["created_by"] if d else None,
                "declared_at": d["updated_at"] if d else None,
            }
        out.append({**dict(c), "cells": cells})

    live = [c for c in out if (c["machines"] or 0) > 0]
    return {
        "document_types": columns,
        "classes": out,
        "progress": {
            "cells": len(live) * len(columns),
            "declared": declared,
            "classes_with_machines": len(live),
            "classes": len(out),
        },
    }


@router.put("/class-papers/{asset_type_id}/{document_type}")
def declare_class_paper(asset_type_id: int, document_type: str, request: Request,
                        body: dict = Body(default={}),
                        db: Session = Depends(get_minehub_db)) -> dict:
    """Settle one cell of the sheet, or hand it back to the derivation.

    REQUIRED and NOT_REQUIRED are the mine's word and override the count.
    A null requirement DELETES the declaration, which is not the same as
    NOT_REQUIRED: it puts the cell back under the two-thirds rule, so the
    answer goes on tracking the fleet instead of being frozen at today's.

    A NOT_REQUIRED that contradicts the fleet needs a reason. Declaring that
    tippers do not need a PUC while thirty-nine of fifty-three carry one is a
    claim about the law, not about the data, and in a year nobody will be
    able to tell it from a misclick. Confirming what the machines already
    show needs no reason — the friction belongs only where the surprise is.

    The reply says how many machines moved on or off the gap list, because
    that is the actual consequence and it is not obvious from the cell.
    """
    _require_manage(request, "set which papers a class of machine carries")

    document_type = (document_type or "").strip().upper()
    if document_type not in DOCUMENT_TYPES:
        raise HTTPException(400, "A class cannot be made to carry a document the "
                                 "register has no place to file. Expected one of "
                                 f"{DOCUMENT_TYPES}.")

    cls = db.execute(text("SELECT asset_type_id, name FROM asset_type "
                          "WHERE asset_type_id = :id AND status = 'ACTIVE'"),
                     {"id": asset_type_id}).mappings().first()
    if not cls:
        raise HTTPException(404, "No such class of machine.")

    requirement = (body.get("requirement") or "").strip().upper() or None
    if requirement not in (None, "REQUIRED", "NOT_REQUIRED"):
        raise HTTPException(400, "requirement must be REQUIRED, NOT_REQUIRED or null.")

    note = (body.get("note") or "").strip() or None
    reminder_days = body.get("reminder_days")
    if reminder_days in ("", None):
        reminder_days = None
    else:
        try:
            reminder_days = int(reminder_days)
        except (TypeError, ValueError):
            raise HTTPException(400, "The warning window must be a whole number of days.")
        if not 1 <= reminder_days <= 365:
            raise HTTPException(400, "The warning window must be between 1 and 365 days.")

    counts = db.execute(text("""
        SELECT machines, machines_holding FROM asset_paper_norm
         WHERE asset_type_id = :id AND document_type = :dt
    """), {"id": asset_type_id, "dt": document_type}).mappings().first()
    total = int(counts["machines"]) if counts else 0
    holding = int(counts["machines_holding"]) if counts else 0
    paper = _paper_label(document_type)

    if requirement == "NOT_REQUIRED" and total and holding * 3 >= total * 2 and not note:
        raise HTTPException(400,
            f"{holding} of {total} carry a {paper} already. Say why the class "
            "does not need one — next year nobody will be able to tell this "
            "from a misclick.")

    GAPS = ("SELECT count(*) FROM asset_paper_gap "
            "WHERE asset_type_id = :id AND document_type = :dt")
    args = {"id": asset_type_id, "dt": document_type}
    before = db.execute(text(GAPS), args).scalar() or 0

    if requirement is None:
        db.execute(text("DELETE FROM asset_type_document "
                        "WHERE asset_type_id = :id AND document_type = :dt"), args)
    else:
        db.execute(text("""
            INSERT INTO asset_type_document (asset_type_id, document_type,
                                             requirement, reminder_days, note, created_by)
            VALUES (:id, :dt, :req, :days, :note, :by)
            ON CONFLICT (asset_type_id, document_type) DO UPDATE
               SET requirement   = EXCLUDED.requirement,
                   reminder_days = EXCLUDED.reminder_days,
                   note          = EXCLUDED.note,
                   updated_at    = now()
        """), {**args, "req": requirement, "days": reminder_days,
               "note": note, "by": _actor(request)})

    # The views read the table, so this sees the write it has not committed
    # yet — which is the point: the number goes back with the answer rather
    # than on the next page load.
    after = db.execute(text(GAPS), args).scalar() or 0
    moved = after - before

    _activity(db, request, "CLASS_PAPER_DECLARED", payload={
        "asset_type_id": asset_type_id, "asset_type": cls["name"],
        "document_type": document_type, "requirement": requirement,
        "reminder_days": reminder_days, "note": note,
        "gaps_before": int(before), "gaps_after": int(after),
    })
    db.commit()

    if moved > 0:
        message = (f"Recorded. {moved} {cls['name']} "
                   f"{'machines' if moved != 1 else 'machine'} with no {paper} "
                   "on record now show as gaps.")
    elif moved < 0:
        message = (f"Recorded. {-moved} {paper} "
                   f"{'gaps are' if moved != -1 else 'gap is'} no longer counted "
                   f"against {cls['name']}.")
    elif requirement is None:
        message = "Back to the two-thirds rule. The gap list is unchanged."
    else:
        message = "Recorded. The gap list is unchanged."

    return {"ok": True, "asset_type_id": asset_type_id,
            "document_type": document_type, "requirement": requirement,
            "gaps_before": int(before), "gaps_after": int(after),
            "message": message}


@router.put("/assets/{asset_id}")
def update_asset(asset_id: int, request: Request, body: dict = Body(...),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """Save a change, recording what actually moved.

    The diff is taken against the stored row rather than trusted from the
    client: a form posts every field it holds, so without comparing, a revision
    would claim forty changes when someone corrected one date.
    """
    before = db.execute(text("SELECT * FROM asset WHERE asset_id = :id"),
                        {"id": asset_id}).mappings().first()
    if not before:
        raise HTTPException(404, "Machine not found.")

    data = _clean(body)
    data.pop("fleet_code", None) if body.get("keep_code") else None
    # Why the stage moved, when it moved, and what it read as it went. None of
    # it is a field on the machine — it belongs to the stage it explains, on
    # asset_lifecycle.
    stage_reason = (body.get("stage_reason") or "").strip() or None
    for key in ("stage_reason", "stage_reason_code", "stage_started_on",
                "stage_expected_back_on", "stage_meter_reading",
                "stage_amount", "stage_reference"):
        data.pop(key, None)

    # Checked before a single write, including the documents: a stage change
    # refused halfway would leave the papers saved against a stage that never
    # happened.
    move = None
    if data.get("status") and data["status"] != before["status"]:
        move = _stage_move(db, request, asset_id, before, body)

    changes: dict = {}
    for key, new_value in data.items():
        old_value = before.get(key)
        if _same(old_value, new_value):
            continue
        changes[key] = {"from": _jsonable(old_value), "to": _jsonable(new_value)}

    # Documents come with the same save. They were not being sent at all, so a
    # renewed insurance date marked the form dirty, enabled the button, posted
    # nothing, and was answered with "nothing changed" — the edit discarded and
    # the message technically true.
    doc_result = _save_documents(db, request, asset_id, body.get("documents"))
    removed = _remove_documents(db, request, asset_id, body.get("removed_documents"))
    if removed:
        doc_result["removed"] = removed
        doc_result["touched"] += len(removed)
        note = f"{len(removed)} removed."
        doc_result["message"] = (doc_result["message"].rstrip(".") + ", " + note
                                 if doc_result["message"].startswith("Documents:")
                                 else "Documents: " + note)

    if not changes and not doc_result["touched"]:
        return {"ok": True, "asset_id": asset_id, "changed": 0,
                "version": before["version"], "message": "Nothing changed.",
                "documents": doc_result}

    if not changes:
        # Only the papers moved. That is a real save and must not be reported as
        # nothing, but it does not make a new version of the machine itself.
        db.commit()
        return {"ok": True, "asset_id": asset_id, "changed": 0,
                "version": before["version"], "documents": doc_result,
                "message": doc_result["message"]}

    cols = list(data.keys())
    # An approved record that is edited goes back to draft: the thing that was
    # approved is no longer the thing on file.
    reset_approval = before["approval_status"] == "APPROVED"
    version = before["version"] + 1

    db.execute(text(
        f"UPDATE asset SET {', '.join(f'{c} = :{c}' for c in cols)}, version = :ver"
        + (", approval_status = 'DRAFT', approved_by = NULL, approved_at = NULL" if reset_approval else "")
        + " WHERE asset_id = :id"
    ), {**data, "ver": version, "id": asset_id})

    # A stage change is a decision with a date and a reason, not an edit to a
    # column. The previous stage is closed and the new one opened, so the
    # register can always say how a machine got where it is.
    if "status" in changes and move:
        # The stage being left ends the day before the new one begins, not
        # today. Dated today while the new stage starts in November, the two
        # overlap and every day-count across them is wrong -- the machine reads
        # as having worked weeks it spent parked. GREATEST keeps a same-day
        # correction legal, where ending it "the day before" would land before
        # that stage began.
        db.execute(text("""
            UPDATE asset_lifecycle
               SET ended_on = GREATEST(CAST(:started AS date) - 1, started_on)
             WHERE asset_id = :a AND ended_on IS NULL
        """), {"a": asset_id, "started": move["started_on"]})

        # The reading as it went. Taken from the machine when the form does not
        # send one, because the register already knows it and a hole here is
        # what makes hours-at-scrap unanswerable later.
        reading = move["meter_reading"]
        if reading is None:
            reading = before["current_reading"]

        db.execute(text("""
            INSERT INTO asset_lifecycle (asset_id, stage, started_on, reason,
                                         reason_code, expected_back_on,
                                         meter_reading, amount, reference,
                                         decided_by, recorded_by)
            VALUES (:a, :s, :started, :why, :code, :back, :read, :amt, :ref,
                    :by, :by)
        """), {"a": asset_id, "s": move["stage"], "started": move["started_on"],
               "why": move["reason"], "code": move["reason_code"],
               "back": move["expected_back_on"], "read": reading,
               "amt": move["amount"], "ref": move["reference"],
               "by": _actor(request)})
        _activity(db, request, "ASSET_STAGE_CHANGED", asset_id=asset_id,
                  payload={"from": changes["status"]["from"],
                           "to": changes["status"]["to"],
                           "reason": move["reason"],
                           "reason_code": move["reason_code"],
                           "started_on": str(move["started_on"]),
                           "expected_back_on": (str(move["expected_back_on"])
                                                if move["expected_back_on"] else None)})

    _revise(db, request, asset_id, version, "UPDATED", changes,
            remarks=body.get("remarks_for_change") or stage_reason)
    _activity(db, request, "ASSET_UPDATED", asset_id=asset_id,
              payload={"version": version, "fields": sorted(changes.keys())})
    db.commit()
    return {"ok": True, "asset_id": asset_id, "version": version,
            "changed": len(changes), "documents": doc_result,
            "approval_reset": reset_approval}


# ── the papers themselves ────────────────────────────────────────────────────
# Files on disk, metadata in a row. Exactly the arrangement operator_document
# already uses — a scanned fitness certificate is not something to keep in a
# column, and not something to lose on a redeploy.

ASSET_DOCUMENT_ROOT = Path(os.environ.get(
    "ASSET_DOCUMENT_ROOT",
    Path(__file__).resolve().parents[2] / "storage" / "assets"))

# What a browser may send. Anything else is refused rather than stored and
# served back later, which is how an upload field becomes a way to host files.
ASSET_FILE_TYPES = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
    "image/heic": ".heic",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}
ASSET_MAX_UPLOAD = 15 * 1024 * 1024


@router.get("/stage-reasons")
def stage_reasons(stage: str | None = Query(None), include_retired: bool = False,
                  db: Session = Depends(get_minehub_db)) -> dict:
    """The reasons a machine can enter a stage for.

    A list the mine keeps rather than a list in the code: the stages
    themselves cannot grow without auditing the fourteen places that hardcode
    which of them mean "not working", but a reason costs nothing to add.
    """
    rows = db.execute(text("""
        SELECT stage_reason_id, stage, code, label, expects_return,
               is_system, is_active, sort_order
          FROM asset_stage_reason
         WHERE (CAST(:stage AS text) IS NULL OR stage = CAST(:stage AS text))
           AND (is_active OR CAST(:all AS boolean))
         ORDER BY stage, sort_order, label
    """), {"stage": stage, "all": include_retired}).mappings().all()
    by_stage: dict[str, list] = {}
    for r in rows:
        by_stage.setdefault(r["stage"], []).append(dict(r))
    return {"reasons": [dict(r) for r in rows], "by_stage": by_stage}


@router.post("/stage-reasons")
def add_stage_reason(request: Request, body: dict = Body(...),
                     db: Session = Depends(get_minehub_db)) -> dict:
    """Add a reason the mine finds it needs."""
    _require_stage_reason(request)
    stage = (body.get("stage") or "").strip().upper()
    label = (body.get("label") or "").strip()
    if not stage or not label:
        raise HTTPException(400, "A reason needs a stage and a label.")
    code = (body.get("code") or "").strip().upper().replace(" ", "_") or \
        re.sub(r"[^A-Z0-9]+", "_", label.upper()).strip("_")[:40]
    try:
        row = db.execute(text("""
            INSERT INTO asset_stage_reason (stage, code, label, expects_return,
                                            sort_order, created_by, updated_by)
            VALUES (:s, :c, :l, :ret, :sort, :by, :by)
            RETURNING stage_reason_id
        """), {"s": stage, "c": code, "l": label,
               "ret": bool(body.get("expects_return")),
               "sort": int(body.get("sort_order") or 100),
               "by": _actor(request)}).scalar()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, f"{stage.title()} already offers a reason "
                                 f"coded {code}.")
    db.commit()
    return {"ok": True, "stage_reason_id": row, "code": code,
            "message": f"Added to {stage.lower().replace('_', ' ')}."}


@router.put("/stage-reasons/{stage_reason_id}")
def edit_stage_reason(stage_reason_id: int, request: Request,
                      body: dict = Body(...),
                      db: Session = Depends(get_minehub_db)) -> dict:
    """Rename a reason, reorder it, or retire it.

    Retire, never delete: a stage change from two years ago still points at
    one of these, and a dangling reason is worse than a retired one.
    """
    _require_stage_reason(request)
    row = db.execute(text("SELECT * FROM asset_stage_reason "
                          "WHERE stage_reason_id = :i"),
                     {"i": stage_reason_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such reason.")

    sets, args = [], {"i": stage_reason_id, "by": _actor(request)}
    if "label" in body and (body.get("label") or "").strip():
        sets.append("label = :l"); args["l"] = body["label"].strip()
    if "is_active" in body:
        sets.append("is_active = :a"); args["a"] = bool(body["is_active"])
    if "expects_return" in body:
        sets.append("expects_return = :r"); args["r"] = bool(body["expects_return"])
    if "sort_order" in body:
        sets.append("sort_order = :o"); args["o"] = int(body["sort_order"] or 100)
    if not sets:
        return {"ok": True, "changed": 0, "message": "Nothing changed."}

    db.execute(text(f"UPDATE asset_stage_reason SET {', '.join(sets)}, "
                    "updated_by = :by, updated_at = now() "
                    "WHERE stage_reason_id = :i"), args)
    db.commit()
    return {"ok": True, "changed": len(sets), "message": "Saved."}


@router.get("/assets/{asset_id}/lifecycle")
def asset_lifecycle(asset_id: int, db: Session = Depends(get_minehub_db)) -> dict:
    """How this machine got where it is, newest first."""
    rows = db.execute(text("""
        SELECT l.asset_lifecycle_id, l.stage, l.started_on, l.ended_on,
               l.reason, l.reason_code, r.label AS reason_label,
               l.expected_back_on, l.meter_reading, l.amount, l.reference,
               l.decided_by, l.recorded_by, l.recorded_at,
               CASE WHEN l.ended_on IS NULL
                    THEN CURRENT_DATE - l.started_on
                    ELSE l.ended_on - l.started_on END AS days
          FROM asset_lifecycle l
          LEFT JOIN asset_stage_reason r
                 ON r.stage = l.stage
                AND lower(btrim(r.code)) = lower(btrim(coalesce(l.reason_code, '')))
         WHERE l.asset_id = :a
         ORDER BY l.started_on DESC, l.asset_lifecycle_id DESC
    """), {"a": asset_id}).mappings().all()
    stages = [dict(r) for r in rows]
    # The corrections made to each stage's date, oldest first, so the history
    # shows the date as it stands AND every date it was before.
    fixes: dict[int, list] = {}
    if db.execute(text("SELECT to_regclass('minehub.asset_lifecycle_correction')")).scalar():
        for c in db.execute(text("""
            SELECT asset_lifecycle_id, old_started_on, new_started_on, reason,
                   corrected_by, corrected_at
              FROM asset_lifecycle_correction WHERE asset_id = :a
             ORDER BY corrected_at"""), {"a": asset_id}).mappings():
            fixes.setdefault(c["asset_lifecycle_id"], []).append(dict(c))
    for s in stages:
        s["corrections"] = fixes.get(s["asset_lifecycle_id"], [])
    return {"asset_id": asset_id, "stages": stages}


@router.put("/assets/{asset_id}/lifecycle/{lifecycle_id}/started-on")
def correct_stage_start(asset_id: int, lifecycle_id: int, request: Request,
                        body: dict = Body(...),
                        db: Session = Depends(get_minehub_db)) -> dict:
    """Correct the day a stage began, keeping a record of the correction.

    For stages dated the day somebody typed them rather than the day they
    happened. The stage row takes the true date -- every day-count reads it --
    and asset_lifecycle_correction keeps what it said before, who changed it,
    when and why (migration 227).

    The stage before it ends the day before this one begins, so it is
    re-closed to match. The new date may not be in the future, may not be
    after this stage ended, and may not be before the stage before it began:
    those would give a stage of negative length, which is the thing the
    ordering rule exists to prevent.
    """
    _require_approver(request)
    why = (body.get("reason") or "").strip()
    if not why:
        raise HTTPException(400, "Say why the date is being corrected. It is "
                                 "kept with the correction.")
    raw = (body.get("started_on") or "").strip()
    if not raw:
        raise HTTPException(400, "Give the date the stage actually began.")
    new = _as_date(raw, "the corrected date")
    if new > date.today():
        raise HTTPException(400, "A stage cannot have begun in the future.")

    row = db.execute(text("""
        SELECT asset_lifecycle_id, stage, started_on, ended_on
          FROM asset_lifecycle
         WHERE asset_lifecycle_id = :l AND asset_id = :a
           FOR UPDATE"""), {"l": lifecycle_id, "a": asset_id}).mappings().first()
    if not row:
        raise HTTPException(404, "That stage is not on this machine's history.")
    if new == row["started_on"]:
        return {"ok": True, "changed": 0, "message": "That is already its date."}
    if row["ended_on"] is not None and new > row["ended_on"]:
        raise HTTPException(400, (
            f"This stage ended on {row['ended_on'].strftime('%d %b %Y')}, so it "
            f"cannot have begun on {new.strftime('%d %b %Y')}."))

    # The stage immediately before this one: the latest that began earlier.
    prev = db.execute(text("""
        SELECT asset_lifecycle_id, stage, started_on, ended_on
          FROM asset_lifecycle
         WHERE asset_id = :a AND asset_lifecycle_id <> :l
           AND (started_on, asset_lifecycle_id) < (:s, :l)
         ORDER BY started_on DESC, asset_lifecycle_id DESC
         LIMIT 1
           FOR UPDATE"""), {"a": asset_id, "l": lifecycle_id,
                            "s": row["started_on"]}).mappings().first()
    prev_new_end = None
    if prev:
        if new < prev["started_on"]:
            raise HTTPException(400, (
                f"Before this the machine was "
                f"{str(prev['stage']).lower().replace('_', ' ')} from "
                f"{prev['started_on'].strftime('%d %b %Y')}, so this stage "
                f"cannot have begun on {new.strftime('%d %b %Y')}. Correct "
                "that stage's date first."))
        prev_new_end = max(new - timedelta(days=1), prev["started_on"])
        db.execute(text("UPDATE asset_lifecycle SET ended_on = :e "
                        "WHERE asset_lifecycle_id = :p"),
                   {"e": prev_new_end, "p": prev["asset_lifecycle_id"]})

    db.execute(text("UPDATE asset_lifecycle SET started_on = :n "
                    "WHERE asset_lifecycle_id = :l"), {"n": new, "l": lifecycle_id})
    db.execute(text("""
        INSERT INTO asset_lifecycle_correction
            (asset_lifecycle_id, asset_id, old_started_on, new_started_on,
             prev_lifecycle_id, prev_old_ended_on, prev_new_ended_on,
             reason, corrected_by)
        VALUES (:l, :a, :old, :new, :p, :pold, :pnew, :why, :by)"""),
        {"l": lifecycle_id, "a": asset_id, "old": row["started_on"], "new": new,
         "p": prev["asset_lifecycle_id"] if prev else None,
         "pold": prev["ended_on"] if prev else None, "pnew": prev_new_end,
         "why": why, "by": _actor(request)})
    _activity(db, request, "ASSET_STAGE_DATE_CORRECTED", asset_id=asset_id,
              payload={"stage": row["stage"], "lifecycle_id": lifecycle_id,
                       "from": str(row["started_on"]), "to": str(new),
                       "reason": why})
    db.commit()
    return {"ok": True, "changed": 1,
            "message": (f"{str(row['stage']).lower().replace('_', ' ').capitalize()} "
                        f"now begins {new.strftime('%d %b %Y')}. The old date "
                        "is kept in the history.")}


@router.get("/assets/{asset_id}/documents")
def list_asset_documents(asset_id: int, db: Session = Depends(get_minehub_db)) -> list[dict]:
    """The papers on file for this machine, newest first."""
    return [dict(r) for r in db.execute(text("""
        SELECT d.asset_document_id, d.asset_compliance_id, d.kind, d.title,
               d.file_name, d.content_type, d.size_bytes, d.uploaded_by,
               d.uploaded_at, c.document_type, c.valid_upto
        FROM asset_document d
        LEFT JOIN asset_compliance c
               ON c.asset_compliance_id = d.asset_compliance_id
        WHERE d.asset_id = :a AND d.status = 'ACTIVE'
        ORDER BY d.uploaded_at DESC
    """), {"a": asset_id}).mappings()]


@router.post("/assets/{asset_id}/documents")
async def upload_asset_document(asset_id: int, request: Request,
                                file: UploadFile = File(...),
                                kind: str = Query("OTHER"),
                                title: str = Query(""),
                                asset_compliance_id: int | None = Query(None),
                                db: Session = Depends(get_minehub_db)) -> dict:
    """Attach a certificate, invoice or permit.

    Attached to a document version rather than to the machine where one is
    given: last year's policy belongs on last year's row, which is what makes
    the renewal history worth keeping.
    """
    _require_manage(request, "attach files to a machine")

    if not db.execute(text("SELECT 1 FROM asset WHERE asset_id = :a"),
                      {"a": asset_id}).first():
        raise HTTPException(404, "Machine not found.")

    suffix = ASSET_FILE_TYPES.get(file.content_type or "")
    if not suffix:
        raise HTTPException(400,
            "That file type cannot be attached. PDFs, images, Word and Excel "
            f"files can (this was {file.content_type or 'unrecognised'}).")

    payload = await file.read()
    if len(payload) > ASSET_MAX_UPLOAD:
        raise HTTPException(400, "That file is larger than 15 MB.")
    if not payload:
        raise HTTPException(400, "That file is empty.")

    ASSET_DOCUMENT_ROOT.mkdir(parents=True, exist_ok=True)
    stored = f"{asset_id}-{uuid4().hex}{suffix}"
    (ASSET_DOCUMENT_ROOT / stored).write_bytes(payload)

    row = db.execute(text("""
        INSERT INTO asset_document (asset_id, asset_compliance_id, kind, title,
                                    file_name, stored_name, content_type,
                                    size_bytes, uploaded_by)
        VALUES (:a, :c, :k, :t, :fn, :sn, :ct, :sz, :by)
        RETURNING asset_document_id, kind, title, file_name, content_type,
                  size_bytes, uploaded_at
    """), {"a": asset_id, "c": asset_compliance_id, "k": (kind or "OTHER").upper(),
           "t": title.strip() or None, "fn": file.filename or stored,
           "sn": stored, "ct": file.content_type, "sz": len(payload),
           "by": _actor(request)}).mappings().first()

    _activity(db, request, "ASSET_DOCUMENT_ATTACHED", asset_id=asset_id,
              payload={"file": file.filename, "kind": kind,
                       "bytes": len(payload)})
    db.commit()
    return dict(row)


@router.get("/assets/{asset_id}/documents/{document_id}")
def download_asset_document(asset_id: int, document_id: int,
                            db: Session = Depends(get_minehub_db)):
    """Hand the file back under the name it was uploaded with."""
    row = db.execute(text("""
        SELECT stored_name, file_name, content_type FROM asset_document
        WHERE asset_document_id = :d AND asset_id = :a AND status = 'ACTIVE'
    """), {"d": document_id, "a": asset_id}).mappings().first()
    if not row:
        raise HTTPException(404, "That file is no longer on file.")

    path = ASSET_DOCUMENT_ROOT / row["stored_name"]
    if not path.exists():
        raise HTTPException(410, "The record is here but the file is missing "
                                 "from storage. It may not have survived a move.")
    return FileResponse(path, filename=row["file_name"],
                        media_type=row["content_type"] or "application/octet-stream")


@router.delete("/assets/{asset_id}/documents/{document_id}")
def remove_asset_document(asset_id: int, document_id: int, request: Request,
                          db: Session = Depends(get_minehub_db)) -> dict:
    """Take a file off the record.

    Marked rather than erased, and the bytes stay: a certificate removed by
    mistake the week before an inspection is not something to discover is gone.
    """
    _require_manage(request, "remove a file from a machine")
    res = db.execute(text("""
        UPDATE asset_document SET status = 'REMOVED'
        WHERE asset_document_id = :d AND asset_id = :a AND status = 'ACTIVE'
    """), {"d": document_id, "a": asset_id})
    if res.rowcount == 0:
        raise HTTPException(404, "That file is no longer on file.")
    _activity(db, request, "ASSET_DOCUMENT_REMOVED", asset_id=asset_id,
              payload={"asset_document_id": document_id})
    db.commit()
    return {"ok": True}


@router.get("/assets/{asset_id}/compliance-history")
def compliance_history(asset_id: int,
                       db: Session = Depends(get_minehub_db)) -> dict:
    """Every version of every certificate, and every correction made to one.

    The question this answers is "what was the insurance on the day of the
    incident", which the current row cannot.
    """
    versions = [dict(r) for r in db.execute(text("""
        SELECT c.asset_compliance_id, c.document_type, c.document_no, c.provider,
               c.valid_from, c.valid_upto, c.amount, c.renewal_no,
               c.superseded_at, c.renewed_from, c.created_by, c.created_at,
               (SELECT count(*) FROM asset_document d
                 WHERE d.asset_compliance_id = c.asset_compliance_id
                   AND d.status = 'ACTIVE')                       AS files
        FROM asset_compliance c
        WHERE c.asset_id = :a
        ORDER BY c.document_type, c.renewal_no DESC, c.created_at DESC
    """), {"a": asset_id}).mappings()]

    corrections = [dict(r) for r in db.execute(text("""
        SELECT r.revision_id, r.asset_compliance_id, r.changes, r.reason,
               r.changed_by, r.changed_at, c.document_type
        FROM asset_compliance_revision r
        JOIN asset_compliance c ON c.asset_compliance_id = r.asset_compliance_id
        WHERE r.asset_id = :a
        ORDER BY r.changed_at DESC
    """), {"a": asset_id}).mappings()]

    by_type: dict[str, list] = {}
    for v in versions:
        by_type.setdefault(v["document_type"], []).append(v)

    return {"asset_id": asset_id, "by_type": by_type,
            "current": [v for v in versions if v["superseded_at"] is None],
            "corrections": corrections,
            "renewals": len([v for v in versions if v["renewed_from"]])}


# ── statutory documents ──────────────────────────────────────────────────────
# A date on a certificate moves for two completely different reasons, and
# collapsing them loses the only record that matters after an incident.
#
#   CORRECTION  the date was typed wrong. One truth; the old value never was.
#               Edited in place, with a revision row saying what it used to be.
#   RENEWAL     the certificate was renewed. Both values were true, each for
#               its own period. Appended, with the old row superseded and
#               kept — it is what proves the machine was covered last March.
#
# Which one it is, is the caller's to say. Guessing from the dates would get it
# wrong exactly when it matters: a renewal backdated to fix an overlap looks
# like a correction, and a correction that moves a date forward looks like a
# renewal.

DOC_FIELDS = ("document_no", "provider", "valid_from", "valid_upto", "amount",
              "issuing_authority", "reminder_days", "remarks")


def _save_documents(db, request: Request, asset_id: int, documents) -> dict:
    """Persist the statutory rows that came with an asset save."""
    if not documents:
        return {"touched": 0, "renewed": [], "corrected": [], "added": [],
                "message": "Nothing changed."}

    current = {r["asset_compliance_id"]: dict(r) for r in db.execute(text("""
        SELECT * FROM asset_compliance
        WHERE asset_id = :a AND superseded_at IS NULL
    """), {"a": asset_id}).mappings()}

    renewed, corrected, added = [], [], []

    for doc in documents:
        if not isinstance(doc, dict):
            continue
        # Normalised the same way the form does, so a type typed here and a
        # type typed there are the same type. Without this, "Road tax",
        # "road tax" and "ROAD_TAX" become three kinds of document and every
        # count that groups by type is quietly wrong.
        kind = re.sub(r"\s+", "_", (doc.get("document_type") or "").strip().upper())
        if not kind:
            continue
        if len(kind) > 40:
            raise HTTPException(400,
                f"'{kind[:30]}…' is too long for a document type. It is a "
                "label the register groups by, not a description — put the "
                "detail in the number or the remarks.")

        incoming = {k: doc.get(k) for k in DOC_FIELDS if k in doc}
        existing_id = doc.get("asset_compliance_id")
        existing = current.get(existing_id) if existing_id else None

        # A renewal supersedes the row the form was holding, so the next save
        # arrives quoting an id that is no longer current. Falling back to the
        # current row of the same type is not a guess: there is exactly one, by
        # construction. Without this, saving twice after a renewal silently
        # creates a duplicate insurance record.
        if existing is None:
            existing = next((row for row in current.values()
                             if row["document_type"] == kind), None)

        if not existing:
            row = db.execute(text("""
                INSERT INTO asset_compliance
                    (asset_id, document_type, document_no, provider, valid_from,
                     valid_upto, amount, created_by)
                VALUES (:a, :t, :no, :prov, CAST(:vf AS date), CAST(:vu AS date),
                        CAST(:amt AS numeric), :by)
                RETURNING asset_compliance_id
            """), {"a": asset_id, "t": kind,
                   "no": _blank(doc.get("document_no")),
                   "prov": _blank(doc.get("provider")),
                   "vf": _blank(doc.get("valid_from")),
                   "vu": _blank(doc.get("valid_upto")),
                   "amt": _blank(doc.get("amount")),
                   "by": _actor(request)}).mappings().first()
            added.append({"document_type": kind,
                          "asset_compliance_id": row["asset_compliance_id"]})
            continue

        diff = {}
        for field in DOC_FIELDS:
            if field not in incoming:
                continue
            # A blank box and an empty column are the same thing. Compared raw,
            # '' against NULL was a change, so every save "corrected" every
            # untouched paper and filled the trail with nothing-to-nothing rows.
            if not _same(_empty_as_none(existing.get(field)),
                         _empty_as_none(incoming[field])):
                diff[field] = {"from": _jsonable(existing.get(field)),
                               "to": _jsonable(incoming[field])}
        if not diff:
            continue

        if str(doc.get("change_type") or "").upper() == "RENEWAL":
            # The old row stops being current and keeps everything it had. The
            # new one carries the new dates and points back at what it replaced.
            new_row = db.execute(text("""
                INSERT INTO asset_compliance
                    (asset_id, document_type, document_no, provider, valid_from,
                     valid_upto, amount, issuing_authority, reminder_days,
                     renewed_from, renewal_no, created_by)
                VALUES (:a, :t, :no, :prov, CAST(:vf AS date), CAST(:vu AS date),
                        CAST(:amt AS numeric), :auth, :rem, :from_id, :n, :by)
                RETURNING asset_compliance_id
            """), {"a": asset_id, "t": kind,
                   "no": _blank(doc.get("document_no")) or existing.get("document_no"),
                   "prov": _blank(doc.get("provider")) or existing.get("provider"),
                   "vf": _blank(doc.get("valid_from")),
                   "vu": _blank(doc.get("valid_upto")),
                   "amt": _blank(doc.get("amount")),
                   "auth": _blank(doc.get("issuing_authority")),
                   "rem": doc.get("reminder_days") or existing.get("reminder_days"),
                   "from_id": existing["asset_compliance_id"],
                   "n": (existing.get("renewal_no") or 1) + 1,
                   "by": _actor(request)}).mappings().first()

            db.execute(text("""
                -- status is left alone on purpose. It says whether the
                -- document was valid — ACTIVE, EXPIRED, NOT_APPLICABLE — and
                -- superseded_at says which version this is. Writing
                -- "SUPERSEDED" into status would conflate the two and lose the
                -- fact that last year's policy was perfectly valid last year.
                UPDATE asset_compliance
                   SET superseded_at = now(), superseded_by = :new
                 WHERE asset_compliance_id = :old
            """), {"new": new_row["asset_compliance_id"],
                   "old": existing["asset_compliance_id"]})

            renewed.append({"document_type": kind,
                            "from": _jsonable(existing.get("valid_upto")),
                            "to": _jsonable(doc.get("valid_upto")),
                            "asset_compliance_id": new_row["asset_compliance_id"]})
        else:
            sets = ", ".join(f"{k} = :{k}" for k in diff)
            params = {k: _blank(incoming[k]) for k in diff}
            db.execute(text(
                f"UPDATE asset_compliance SET {sets}, updated_at = now() "
                f"WHERE asset_compliance_id = :id"),
                {**params, "id": existing["asset_compliance_id"]})

            db.execute(text("""
                INSERT INTO asset_compliance_revision
                    (asset_compliance_id, asset_id, changes, reason, changed_by)
                VALUES (:c, :a, CAST(:ch AS jsonb), :why, :by)
            """), {"c": existing["asset_compliance_id"], "a": asset_id,
                   "ch": json.dumps(diff, default=_jsonable),
                   "why": _blank(doc.get("change_reason")), "by": _actor(request)})

            corrected.append({"document_type": kind, "fields": sorted(diff)})

    touched = len(renewed) + len(corrected) + len(added)
    if touched:
        _activity(db, request, "ASSET_DOCUMENTS_SAVED", asset_id=asset_id,
                  payload={"renewed": renewed, "corrected": corrected,
                           "added": [a["document_type"] for a in added]})

    parts = []
    if renewed:
        parts.append(f"{len(renewed)} renewed")
    if corrected:
        parts.append(f"{len(corrected)} corrected")
    if added:
        parts.append(f"{len(added)} added")

    return {"touched": touched, "renewed": renewed, "corrected": corrected,
            "added": added,
            "message": ("Documents: " + ", ".join(parts) + "."
                        if parts else "Nothing changed.")}


def _remove_documents(db, request: Request, asset_id: int, ids) -> list:
    """Take papers off a machine that the sheet's bin button removed.

    The bin only ever dropped the row from the screen. Nothing was sent, so the
    paper came back on the next load and the removal looked like it had failed.

    The row is not deleted. It is closed — superseded with no successor — so it
    leaves every "in force" list and alert, and the record that the machine
    once carried it stays, with who removed it in the revision trail.
    """
    if not ids:
        return []
    wanted = {int(i) for i in ids if str(i).strip().isdigit()}
    if not wanted:
        return []
    rows = db.execute(text("""
        UPDATE asset_compliance
           SET superseded_at = now(), updated_at = now()
         WHERE asset_id = :a AND superseded_at IS NULL
           AND asset_compliance_id IN :ids
        RETURNING asset_compliance_id, document_type
    """).bindparams(bindparam("ids", expanding=True)),
        {"a": asset_id, "ids": sorted(wanted)}).mappings().all()
    if rows:
        db.execute(text("""
            INSERT INTO asset_compliance_revision
                (asset_compliance_id, asset_id, changes, reason, changed_by)
            VALUES (:c, :a, CAST(:ch AS jsonb), :why, :by)
        """), [{"c": r["asset_compliance_id"], "a": asset_id,
                "ch": json.dumps({"removed": {"from": False, "to": True}}),
                "why": "Removed from the machine sheet", "by": _actor(request)}
               for r in rows])
    if rows:
        _activity(db, request, "ASSET_DOCUMENTS_SAVED", asset_id=asset_id,
                  payload={"removed": [r["document_type"] for r in rows]})
    return [{"document_type": r["document_type"],
             "asset_compliance_id": r["asset_compliance_id"]} for r in rows]


def _empty_as_none(value):
    """'' and '   ' are NULL; everything else — numbers, dates — as it was."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _blank(value):
    """Empty string means "not given", which in a date column is NULL."""
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value or None


def _same(a, b) -> bool:
    """Whether a stored value and a submitted one mean the same thing.

    Forms return strings; the database returns dates, Decimals and ints. Without
    normalising, every save would look like a change to every field.
    """
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, (int, float, Decimal)) or isinstance(b, (int, float, Decimal)):
        try:
            return Decimal(str(a)) == Decimal(str(b))
        except (InvalidOperation, ValueError):
            pass
    return str(a).strip() == str(b).strip()


def _jsonable(v):
    if v is None:
        return None
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _revise(db, request: Request, asset_id: int, version: int, action: str,
            changes: dict, remarks: str | None = None) -> None:
    """Append a revision. Snapshots the record so any version can be read back
    without replaying everything before it."""
    snap = db.execute(text("SELECT * FROM asset WHERE asset_id = :id"),
                      {"id": asset_id}).mappings().first()
    db.execute(text(
        "INSERT INTO asset_revision (asset_id, version, action, changes, snapshot, remarks, changed_by) "
        "VALUES (:a, :v, :act, CAST(:ch AS jsonb), CAST(:sn AS jsonb), :rm, :by)"
    ), {"a": asset_id, "v": version, "act": action,
        "ch": json.dumps(changes, default=str),
        "sn": json.dumps({k: _jsonable(v) for k, v in dict(snap).items()}, default=str) if snap else None,
        "rm": remarks, "by": _actor(request)})


# --------------------------------------------------------------- approval
@router.post("/assets/{asset_id}/submit")
def submit_asset(asset_id: int, request: Request, body: dict = Body(default={}),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """Put a machine forward for approval."""
    row = db.execute(text(
        "SELECT approval_status, version, fleet_code, asset_type_id, ownership, owner_party_id, "
        "       plant_id, org_unit_id FROM asset WHERE asset_id = :id"
    ), {"id": asset_id}).first()
    if not row:
        raise HTTPException(404, "Machine not found.")

    # The rules a draft was excused from. Everything missing is named at once —
    # being sent back three times for one field each is how a form earns its
    # reputation.
    missing = []
    if not row[2] or row[2].startswith("DRAFT-"):
        missing.append("a fleet code")
    if not row[3]:
        missing.append("an equipment type")
    if row[4] == "HIRED" and not row[5]:
        missing.append("the contractor that owns it")
    if not row[6]:
        missing.append("a plant")
    if not row[7]:
        missing.append("a department")
    if missing:
        raise HTTPException(400, "Before this can go for approval it needs "
                                 + ", ".join(missing[:-1]) + (" and " if len(missing) > 1 else "")
                                 + missing[-1] + ".")

    if row[0] == "SUBMITTED":
        raise HTTPException(400, "This machine is already awaiting approval.")
    if row[0] == "APPROVED":
        raise HTTPException(400, "This machine is already approved.")

    db.execute(text(
        "UPDATE asset SET approval_status = 'SUBMITTED', submitted_by = :by, "
        "submitted_at = now() WHERE asset_id = :id"
    ), {"by": _actor(request), "id": asset_id})
    _revise(db, request, asset_id, row[1], "SUBMITTED", {}, remarks=body.get("remarks"))
    db.commit()
    return {"ok": True, "approval_status": "SUBMITTED"}


@router.post("/assets/{asset_id}/approve")
def approve_asset(asset_id: int, request: Request, body: dict = Body(default={}),
                  db: Session = Depends(get_minehub_db)) -> dict:
    """Accept a machine onto the register.

    Approving your own submission is refused. One person doing both halves is
    not review, and the register is what contractor billing and statutory
    compliance are later read from.
    """
    _require_approver(request)
    row = db.execute(text(
        "SELECT approval_status, version, submitted_by FROM asset WHERE asset_id = :id"
    ), {"id": asset_id}).first()
    if not row:
        raise HTTPException(404, "Machine not found.")
    if row[0] != "SUBMITTED":
        raise HTTPException(400, "Only a machine awaiting approval can be approved.")
    own = bool(row[2]) and row[2] == _actor(request)
    # The same exception the operator register makes, for the same reason: two
    # people are the point, and the one account that has to be able to finish
    # the job alone cannot be held to it. It is recorded rather than hidden.
    if own and "platform.settings" not in (getattr(request.state, "permissions", None) or set()):
        raise HTTPException(
            403, "You submitted this machine — someone else has to approve it.")

    db.execute(text(
        "UPDATE asset SET approval_status = 'APPROVED', approved_by = :by, "
        "approved_at = now() WHERE asset_id = :id"
    ), {"by": _actor(request), "id": asset_id})
    note = body.get("remarks")
    if own:
        note = ((note + " · ") if note else "") + "Self-approved by the platform owner"
    _revise(db, request, asset_id, row[1], "APPROVED", {}, remarks=note)
    _activity(db, request, "ASSET_APPROVED", asset_id=asset_id, payload={"self_approved": own})
    db.commit()
    return {"ok": True, "approval_status": "APPROVED", "self_approved": own}


@router.post("/assets/{asset_id}/send-back")
def send_back_asset(asset_id: int, request: Request, body: dict = Body(default={}),
                    db: Session = Depends(get_minehub_db)) -> dict:
    """Return a machine for correction, with a reason."""
    _require_approver(request)
    remarks = (body.get("remarks") or "").strip()
    if not remarks:
        raise HTTPException(400, "Say what needs correcting — a bare rejection helps nobody.")

    row = db.execute(text(
        "SELECT approval_status, version FROM asset WHERE asset_id = :id"
    ), {"id": asset_id}).first()
    if not row:
        raise HTTPException(404, "Machine not found.")
    if row[0] != "SUBMITTED":
        raise HTTPException(400, "Only a machine awaiting approval can be sent back.")

    db.execute(text("UPDATE asset SET approval_status = 'SENT_BACK' WHERE asset_id = :id"),
               {"id": asset_id})
    _revise(db, request, asset_id, row[1], "SENT_BACK", {}, remarks=remarks)
    db.commit()
    return {"ok": True, "approval_status": "SENT_BACK"}


@router.delete("/assets/{asset_id}")
def discard_draft(asset_id: int, request: Request,
                  db: Session = Depends(get_minehub_db)) -> dict:
    """Throw away a draft.

    Only a draft, and only one that has never been approved. Anything that has
    been through approval is what other people have acted on, and removing it
    would leave their decisions pointing at nothing — those are retired by
    status instead.

    The revision trail goes with the row, since it only ever described a record
    that no longer exists. What survives is the activity log, which is append
    only and keeps the fact that this fleet code was registered and discarded.
    """
    row = db.execute(text(
        "SELECT approval_status, fleet_code, nickname FROM asset WHERE asset_id = :id"
    ), {"id": asset_id}).first()
    if not row:
        raise HTTPException(404, "Machine not found.")
    if row[0] not in ("DRAFT", "SENT_BACK"):
        raise HTTPException(
            400, "Only a draft can be discarded. This one has been through approval — "
                 "set its status to Disposed instead, so the history it carries stays readable.")

    _activity(db, request, "ASSET_DISCARDED",
              payload={"fleet_code": row[1], "nickname": row[2], "was": row[0]})
    db.execute(text("DELETE FROM asset WHERE asset_id = :id"), {"id": asset_id})
    db.commit()
    return {"ok": True, "discarded": row[1]}


@router.post("/assets/{asset_id}/revert")
def revert_asset(asset_id: int, request: Request, body: dict = Body(default={}),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """Put a machine back the way an earlier revision found it.

    The earlier state is written as a new revision rather than by deleting the
    ones after it: an undo that erases its own evidence is not an audit trail.
    Anyone reading the history sees the change, and sees it being taken back.
    """
    target = body.get("revision_id")
    rows = db.execute(text(
        "SELECT revision_id, version, snapshot FROM asset_revision "
        "WHERE asset_id = :id ORDER BY revision_id DESC LIMIT 2"
    ), {"id": asset_id}).mappings().all()
    if len(rows) < 2 and not target:
        raise HTTPException(400, "There is nothing to go back to yet.")

    if target:
        snap_row = db.execute(text(
            "SELECT version, snapshot FROM asset_revision "
            "WHERE asset_id = :id AND revision_id = :r"
        ), {"id": asset_id, "r": target}).mappings().first()
        if not snap_row:
            raise HTTPException(404, "That revision is not on this machine.")
    else:
        snap_row = rows[1]          # the state before the most recent change

    snap = snap_row["snapshot"] or {}
    before = db.execute(text("SELECT * FROM asset WHERE asset_id = :id"),
                        {"id": asset_id}).mappings().first()
    if not before:
        raise HTTPException(404, "Machine not found.")

    # Only the fields a person edits are restored. Identity, timestamps and the
    # approval state are not part of what an undo means.
    restore = {k: snap.get(k) for k in ASSET_FIELDS if k in snap}
    changes = {k: {"from": _jsonable(before.get(k)), "to": _jsonable(v)}
               for k, v in restore.items() if not _same(before.get(k), v)}
    if not changes:
        return {"ok": True, "changed": 0, "message": "It already looks like that."}

    version = before["version"] + 1
    db.execute(text(
        f"UPDATE asset SET {', '.join(f'{c} = :{c}' for c in restore)}, version = :ver "
        "WHERE asset_id = :id"
    ), {**restore, "ver": version, "id": asset_id})

    _revise(db, request, asset_id, version, "UPDATED", changes,
            remarks=f"Reverted to v{snap_row['version']}")
    _activity(db, request, "ASSET_REVERTED", asset_id=asset_id,
              payload={"to_version": snap_row["version"], "fields": sorted(changes)})
    db.commit()
    return {"ok": True, "version": version, "changed": len(changes),
            "reverted_to": snap_row["version"]}


@router.get("/assets/{asset_id}/revisions")
def asset_revisions(asset_id: int, db: Session = Depends(get_minehub_db)) -> list[dict]:
    """The full history of one machine, newest first.

    Carries the name beside the employee id it was recorded against. The id is
    what makes the trail reliable; the name is what makes anyone read it.
    """
    rows = db.execute(text(
        "SELECT revision_id, version, action, changes, remarks, changed_by, changed_at "
        "FROM asset_revision WHERE asset_id = :id ORDER BY changed_at DESC, revision_id DESC"
    ), {"id": asset_id}).mappings().all()

    names = people.names_for(db, [r["changed_by"] for r in rows])
    out = [{**dict(r), "changed_by_name": names.get(r["changed_by"])} for r in rows]
    return _name_the_ids(db, out)


# Every field in a revision that holds a key rather than a value, and where
# the thing it points at is named.
_REFERENCED = {
    "asset_type_id":     ("asset_type",   "asset_type_id",   "name"),
    "org_unit_id":       ("org_unit",     "org_unit_id",     "name"),
    "plant_id":          ("plant",        "plant_id",        "name"),
    "home_location_id":  ("location",     "location_id",     "name"),
    "owner_party_id":    ("party",        "party_id",        "display_name"),
    "supplier_party_id": ("party",        "party_id",        "display_name"),
    "tipper_class_id":   ("tipper_class", "tipper_class_id", "label"),
}


def _name_the_ids(db: Session, revisions: list[dict]) -> list[dict]:
    """Put names where the trail recorded keys.

    A HISTORY THAT READS "DEPARTMENT — TO 41" RECORDS NOTHING ANYONE CAN USE.
    The revision is stored as the column changed and the values either side of
    it, which for a foreign key means an integer. On the screen that became
    "Equipment type 0 to 32" -- true, unreadable, and worse than useless to
    the person asking what somebody changed last Tuesday.

    Resolved here rather than in the browser on purpose. The form's dropdowns
    carry only what is still selectable, so a department since closed, or a
    contractor whose row was retired, would stay a number there forever --
    and the old value in a history is exactly the kind of thing that gets
    retired. Reading the lookup tables directly keeps the name even then.

    An id with nothing behind it is shown as "#41" rather than silently
    blanked: a key that points nowhere is itself worth seeing.
    """
    wanted: dict[str, set[int]] = {}
    for rev in revisions:
        for field, pair in (rev.get("changes") or {}).items():
            if field not in _REFERENCED or not isinstance(pair, dict):
                continue
            for side in ("from", "to"):
                v = pair.get(side)
                if isinstance(v, int):
                    wanted.setdefault(field, set()).add(v)
    if not wanted:
        return revisions

    # One query per table, not one per id.
    found: dict[str, dict[int, str]] = {}
    for field, ids in wanted.items():
        table, key, label = _REFERENCED[field]
        rows = db.execute(
            text(f"SELECT {key} AS id, {label} AS name FROM {table} WHERE {key} = ANY(:ids)"),
            {"ids": list(ids)}).mappings().all()
        found[field] = {r["id"]: r["name"] for r in rows if r["name"]}

    for rev in revisions:
        changes = rev.get("changes") or {}
        for field, pair in changes.items():
            if field not in found or not isinstance(pair, dict):
                continue
            for side in ("from", "to"):
                v = pair.get(side)
                if isinstance(v, int):
                    pair[side] = found[field].get(v) or f"#{v}"
    return revisions


# -------------------------------------------------------------- identities
@router.get("/assets/{asset_id}/identities")
def list_identities(asset_id: int, db: Session = Depends(get_minehub_db)) -> list[dict]:
    rows = db.execute(text("""
        SELECT asset_identity_id, system, external_code, valid_from, valid_to
        FROM asset_identity WHERE asset_id = :id ORDER BY system
    """), {"id": asset_id}).mappings().all()
    return [dict(r) for r in rows]


@router.post("/assets/{asset_id}/identities")
def add_identity(asset_id: int, request: Request, body: dict = Body(...),
                 db: Session = Depends(get_minehub_db)) -> dict:
    system = (body.get("system") or "").upper()
    code = (body.get("external_code") or "").strip()
    if system not in IDENTITY_SYSTEMS:
        raise HTTPException(400, f"System must be one of {IDENTITY_SYSTEMS}.")
    if not code:
        raise HTTPException(400, "The external code is required.")

    # A code in a system points at exactly one machine. Say which one, rather
    # than reporting a constraint violation.
    clash = db.execute(text("""
        SELECT a.fleet_code FROM asset_identity i JOIN asset a ON a.asset_id = i.asset_id
        WHERE i.system = :s AND i.external_code = :c
    """), {"s": system, "c": code}).first()
    if clash:
        raise HTTPException(409, f"'{code}' in {system} is already mapped to {clash[0]}.")

    db.execute(text("""
        INSERT INTO asset_identity (asset_id, system, external_code, created_by)
        VALUES (:id, :s, :c, :by)
    """), {"id": asset_id, "s": system, "c": code, "by": _actor(request)})
    _activity(db, request, "ASSET_IDENTITY_LINKED", asset_id=asset_id,
              payload={"system": system, "external_code": code})
    db.commit()
    return {"ok": True}


@router.delete("/assets/identities/{asset_identity_id}")
def remove_identity(asset_identity_id: int, request: Request,
                    db: Session = Depends(get_minehub_db)) -> dict:
    row = db.execute(text("""
        SELECT asset_id, system, external_code FROM asset_identity WHERE asset_identity_id = :id
    """), {"id": asset_identity_id}).first()
    if not row:
        raise HTTPException(404, "Identity not found.")
    db.execute(text("DELETE FROM asset_identity WHERE asset_identity_id = :id"),
               {"id": asset_identity_id})
    _activity(db, request, "ASSET_IDENTITY_UNLINKED", asset_id=row[0],
              payload={"system": row[1], "external_code": row[2]})
    db.commit()
    return {"ok": True}


# ----------------------------------------------------- the weekly digest
@router.get("/compliance-digest")
def compliance_digest(db: Session = Depends(get_minehub_db)) -> dict:
    """This week's paper position, as the bell would put it.

    Readable on demand so the wording can be seen without waiting for a
    Monday, and so a reader who wants the summary rather than the list has
    somewhere to get it.
    """
    d = compliance_digest_svc.build(db)
    return {
        "week_of": d.week_of.isoformat(),
        "severity": d.severity,
        "title": d.title(),
        "detail": d.detail(),
        "blocked_machines": d.blocked_machines,
        "blocked_papers": d.blocked_papers,
        "expiring_machines": d.expiring_machines,
        "lapsed_this_week": d.lapsed_this_week,
        "renewed_this_week": d.renewed_this_week,
        "in_hand": d.in_hand,
        "stalled": d.stalled,
        "fleet_in_operation": d.fleet_in_operation,
        "worst": d.worst,
    }


@router.post("/compliance-digest/send")
def send_compliance_digest(request: Request,
                           db: Session = Depends(get_minehub_db)) -> dict:
    """Raise this week's digest into the bell now, rather than on Monday.

    The scheduler calls the same two functions. This exists so the first one
    does not have to wait for a Monday to be seen, and so a week that moved
    a lot can be pushed out again without a deployment.
    """
    d = compliance_digest_svc.build(db)
    key = compliance_digest_svc.raise_episode(db, d)
    _activity(db, request, "COMPLIANCE_DIGEST_SENT",
              payload={"alert_key": key, "title": d.title()})
    db.commit()
    return {"ok": True, "raised": key is not None, "alert_key": key,
            "title": d.title(), "detail": d.detail()}


# ------------------------------------------------- acting from the alert row
#: What the alert row offers. Each one is a thing somebody actually does
#: about an expiring paper, named the way they would say it.
COMPLIANCE_ACTIONS = (
    "RENEWAL_APPLIED",    # sent off to the authority
    "RENEWAL_PAID",       # money has gone out
    "RENEWAL_RECEIVED",   # the paper is back, not yet filed
    "RENEWAL_DROPPED",    # it was not actually in hand after all
    "NOT_APPLICABLE",     # this machine does not carry this document
    "REINSTATE",          # it does after all -- undo the above
    "ASSIGN",             # somebody owns chasing it
    "UNASSIGN",
)

#: The stage each renewal action moves the case to. RENEWAL_DROPPED clears it.
_RENEWAL_STAGE = {
    "RENEWAL_APPLIED": "APPLIED",
    "RENEWAL_PAID": "PAID",
    "RENEWAL_RECEIVED": "RECEIVED",
    "RENEWAL_DROPPED": None,
}


@router.post("/compliance/{asset_compliance_id}/action")
def compliance_action(asset_compliance_id: int, request: Request,
                      body: dict = Body(...),
                      db: Session = Depends(get_minehub_db)) -> dict:
    """Do something about an alert without leaving the list.

    Everything here was already possible by opening the machine, finding the
    document among its others and editing a field. Nobody did, because the
    alert list is where you find out and the register is where you act, and
    the trip between them is long enough that a 30-second job becomes a
    tomorrow job.

    FILING A RENEWAL IS NOT HERE. That needs the new number and the new
    dates, which is the document form's job -- and it supersedes this row
    rather than editing it, so it would be the one action on this endpoint
    that destroys the thing the others describe. What is here is the middle
    of a renewal, which had nowhere to live at all.

    Every change is written to asset_compliance_revision alongside the ones
    the form makes. That is the whole reason these are columns rather than a
    case table of their own: the audit trail already existed.
    """
    action = (body.get("action") or "").strip().upper()
    if action not in COMPLIANCE_ACTIONS:
        raise HTTPException(400, f"Unknown action. Expected one of {COMPLIANCE_ACTIONS}.")

    row = db.execute(text("""
        SELECT c.*, a.fleet_code
          FROM asset_compliance c JOIN asset a ON a.asset_id = c.asset_id
         WHERE c.asset_compliance_id = :id
    """), {"id": asset_compliance_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such document.")
    if row["superseded_at"] is not None:
        raise HTTPException(409,
            "That document has already been renewed; act on the current one.")

    note = (body.get("note") or "").strip() or None
    sets: dict[str, object] = {}

    if action in _RENEWAL_STAGE:
        if row["status"] != "ACTIVE":
            raise HTTPException(409,
                "This document is marked not applicable. Reinstate it before "
                "recording a renewal against it.")
        stage = _RENEWAL_STAGE[action]
        sets["renewal_stage"] = stage
        if stage is None:
            sets["renewal_started_on"] = None
            sets["renewal_ref"] = None
        else:
            # The clock starts when the renewal was first applied for, not
            # each time it moves on. Overwriting it at PAID would make every
            # case look a day old however long it has really been sitting.
            if row["renewal_started_on"] is None:
                sets["renewal_started_on"] = date.today()
            ref = (body.get("renewal_ref") or "").strip()
            if ref:
                sets["renewal_ref"] = ref

    elif action == "NOT_APPLICABLE":
        reason = (body.get("reason") or "").strip()
        if not reason:
            raise HTTPException(400,
                "Say why this machine does not need this document. A row that "
                "leaves the list without a reason is one somebody has to "
                "rediscover.")
        sets["status"] = "NOT_APPLICABLE"
        sets["excused_reason"] = reason
        # A paper you do not need is not a paper you are chasing.
        sets["renewal_stage"] = None
        sets["renewal_started_on"] = None
        sets["renewal_ref"] = None

    elif action == "REINSTATE":
        if row["status"] == "ACTIVE":
            raise HTTPException(409, "That document is already on the list.")
        sets["status"] = "ACTIVE"
        sets["excused_reason"] = None

    elif action == "ASSIGN":
        who = (str(body.get("assigned_to") or "")).strip()
        if not who:
            raise HTTPException(400, "Who is it assigned to?")
        sets["assigned_to"] = who

    elif action == "UNASSIGN":
        sets["assigned_to"] = None

    # Nothing to do is not an error, and saying so beats writing an audit row
    # that records no change.
    diff = {k: {"from": _jsonable(row.get(k)), "to": _jsonable(v)}
            for k, v in sets.items() if not _same(row.get(k), v)}
    if not diff:
        return {"ok": True, "changed": False, "message": "Already that way."}

    assignments = ", ".join(f"{k} = :{k}" for k in sets)
    db.execute(text(
        f"UPDATE asset_compliance SET {assignments}, updated_at = now() "
        f"WHERE asset_compliance_id = :id"), {**sets, "id": asset_compliance_id})

    db.execute(text("""
        INSERT INTO asset_compliance_revision
            (asset_compliance_id, asset_id, changes, reason, changed_by)
        VALUES (:c, :a, CAST(:ch AS jsonb), :why, :by)
    """), {"c": asset_compliance_id, "a": row["asset_id"],
           "ch": json.dumps(diff, default=_jsonable),
           "why": note or action.replace("_", " ").lower(),
           "by": _actor(request)})

    _activity(db, request, f"COMPLIANCE_{action}", asset_id=row["asset_id"],
              payload={"document_type": row["document_type"],
                       "fleet_code": row["fleet_code"],
                       "asset_compliance_id": asset_compliance_id,
                       "note": note})
    db.commit()
    return {"ok": True, "changed": True,
            "message": _action_message(action, row["fleet_code"], row["document_type"])}


def _action_message(action: str, fleet_code: str, document_type: str) -> str:
    """What to tell somebody who just pressed the button.

    Named for what happened to the machine, not to the row -- "MAN-11 PUC"
    is what they were looking at; asset_compliance_id is not.
    """
    what = f"{fleet_code} {document_type.replace('_', ' ').title()}"
    return {
        "RENEWAL_APPLIED": f"{what}: renewal applied.",
        "RENEWAL_PAID": f"{what}: payment recorded.",
        "RENEWAL_RECEIVED": f"{what}: paper received. File it to close the renewal.",
        "RENEWAL_DROPPED": f"{what}: renewal cleared.",
        "NOT_APPLICABLE": f"{what} is no longer on the list.",
        "REINSTATE": f"{what} is back on the list.",
        "ASSIGN": f"{what} assigned.",
        "UNASSIGN": f"{what} unassigned.",
    }.get(action, "Done.")


# ------------------------------------------------------- unmapped telematics
def _link_candidates(db: Session) -> list[Candidate]:
    """Machines a telematics name could still be pointed at.

    A machine that already carries a TELEMATICS identity is left out: one feed
    name per machine, and once MAN-11 is spoken for it should stop being
    offered for anything else.

    RETIRED MACHINES STAY IN. The first version of this filtered them out, on
    the reasoning that you should not point a live feed at a scrapped machine.
    That is backwards. What is queued here is history -- EX-6 ran until it was
    cannibalised, and those hours are EX-6's whether or not it will run again.
    Dropping retired machines left its feed with nothing to attach to and no
    way for a person to attach it by hand either.
    """
    return [Candidate(
        asset_id=r["asset_id"], fleet_code=r["fleet_code"],
        nickname=r["nickname"] or "", registration_no=r["registration_no"] or "",
        model=r["model"] or "", asset_type=r["asset_type"] or "",
    ) for r in db.execute(text("""
        SELECT a.asset_id, a.fleet_code, a.nickname, a.registration_no, a.model,
               t.name AS asset_type
          FROM asset a
          LEFT JOIN asset_type t ON t.asset_type_id = a.asset_type_id
         WHERE NOT EXISTS (SELECT 1 FROM asset_identity i
                            WHERE i.asset_id = a.asset_id AND i.system = 'TELEMATICS')
    """)).mappings().all()]


# What each telematics name has delivered, kept for a few minutes.
#
# Both endpoints below used to group the raw feed tables on every load --
# 5.3 million rows between them, 2.1 s for feed health and 1.0 s for the
# unmapped list (pg_stat_statements, 16 Dec 2026). One grouping now serves
# both, per worker, for _SEEN_TTL seconds.
#
# The feed itself arrives every minute, so a cached answer can be up to ten
# minutes behind it. Nothing on the screen is that fine: feed health warns
# after two silent DAYS, and the unmapped list shows a date and a row count.
# Checked against the uncached queries on 16 Dec 2026: identical apart from
# the minute that had arrived in between.
#
# Only the feed-side figures are cached. Which names are LINKED is read live
# on every request, so a name linked a moment ago leaves the queue at once.
import threading as _threading
import time as _time

_SEEN_TTL = 600
_seen_cache: dict = {"at": 0.0, "rows": None}
_seen_lock = _threading.Lock()


def _telematics_seen(db: Session) -> list[dict]:
    """[{vehicle_desc, feed, rows_, last_seen}] per name per feed."""
    now = _time.monotonic()
    rows = _seen_cache["rows"]
    if rows is not None and now - _seen_cache["at"] < _SEEN_TTL:
        return rows
    with _seen_lock:            # one recount at a time, not one per waiting request
        if _seen_cache["rows"] is not None and _time.monotonic() - _seen_cache["at"] < _SEEN_TTL:
            return _seen_cache["rows"]
        rows = [dict(r) for r in db.execute(text("""
            SELECT vehicle_desc, 'MAN' AS feed, count(*) AS rows_,
                   max(trip_date) AS last_seen
            FROM technoton_man_utilization GROUP BY vehicle_desc
            UNION ALL
            SELECT vehicle_desc, 'EQUIPMENT', count(*), max(trip_date)
            FROM technoton_rest_equipment_utilization GROUP BY vehicle_desc
        """)).mappings().all()]
        _seen_cache.update(at=_time.monotonic(), rows=rows)
        return rows


@router.get("/unmapped-telematics")
def unmapped_telematics(db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Telematics names the platform cannot attribute to any machine.

    THIS IS A LINKING QUEUE, NOT A REGISTRATION QUEUE. Nearly every name here
    belongs to a machine the register already holds under a different spelling:
    the feed says MAN11, the register says MAN-11. Registering them would hand
    the mine a second record for a tipper it already owns and split that
    tipper's history across both -- so each row carries the machine it most
    likely means, and the action is to link it.

    The suggestion comes with its reason because a suggestion nobody can check
    is worse than none. Where the name could mean more than one machine there
    is no suggestion and a person decides.
    """
    linked = {r[0] for r in db.execute(text(
        "SELECT external_code FROM asset_identity WHERE system = 'TELEMATICS'"))}
    today = date.today()
    rows = [dict(r, days_silent=(today - r["last_seen"].date()).days
                 if r["last_seen"] is not None else None)
            for r in _telematics_seen(db)
            # NULL names never matched NOT EXISTS (= NULL is not true), so
            # they were always listed; keep that.
            if r["vehicle_desc"] is None or r["vehicle_desc"] not in linked]
    rows.sort(key=lambda r: (r["feed"], r["vehicle_desc"] is None, r["vehicle_desc"] or ""))

    candidates = _link_candidates(db)
    out = []
    for r in rows:
        d = dict(r)
        s = suggest(d["vehicle_desc"], candidates)
        d["suggested_asset_id"] = s.asset_id if s else None
        d["suggested_fleet_code"] = s.fleet_code if s else None
        d["suggested_nickname"] = s.nickname if s else None
        d["suggested_reason"] = s.reason if s else None
        out.append(d)
    return out


@router.get("/telematics-feed-health")
def telematics_feed_health(db: Session = Depends(get_minehub_db)) -> dict:
    """When each feed last delivered anything.

    The unmapped list used to be headed "machines transmitting", which was
    true when it was written. Whether it is still true is a question only the
    feed can answer, so it is asked rather than assumed.
    """
    today = date.today()
    feeds = []
    seen = _telematics_seen(db)
    for name in ("MAN", "EQUIPMENT"):
        mine = [r for r in seen if r["feed"] == name]
        last = max((r["last_seen"] for r in mine if r["last_seen"] is not None), default=None)
        feeds.append({
            "feed": name,
            "rows_": sum(r["rows_"] for r in mine),
            "names": sum(1 for r in mine if r["vehicle_desc"] is not None),
            "last_seen": last,
            "days_silent": (today - last.date()).days if last is not None else None,
        })
    silent = [f["days_silent"] for f in feeds if f["days_silent"] is not None]
    return {"feeds": feeds, "days_silent": min(silent) if silent else None}


@router.post("/telematics/link")
def link_telematics(request: Request, body: dict = Body(...),
                    db: Session = Depends(get_minehub_db)) -> dict:
    """Point telematics names at machines already in the register.

    Takes a batch because the sensible way to clear this queue is to confirm
    the obvious ones together. One bad row does not abort the rest -- it comes
    back named in `skipped`, so a partial success is visible rather than
    silently total or silently nothing.
    """
    links = body.get("links") or []
    if not isinstance(links, list) or not links:
        raise HTTPException(400, "Nothing to link.")
    if len(links) > 200:
        raise HTTPException(400, "Too many at once; link 200 or fewer.")

    actor = _actor(request)
    linked: list[dict] = []
    skipped: list[dict] = []

    for item in links:
        code = (str(item.get("external_code") or "")).strip()
        asset_id = item.get("asset_id")
        if not code or not asset_id:
            skipped.append({"external_code": code, "why": "Needs both a name and a machine."})
            continue

        target = db.execute(text(
            "SELECT fleet_code FROM asset WHERE asset_id = :a"
        ), {"a": asset_id}).first()
        if not target:
            skipped.append({"external_code": code, "why": "That machine is not in the register."})
            continue

        clash = db.execute(text("""
            SELECT a.fleet_code FROM asset_identity i JOIN asset a ON a.asset_id = i.asset_id
            WHERE i.system = 'TELEMATICS' AND i.external_code = :c
        """), {"c": code}).first()
        if clash:
            skipped.append({"external_code": code,
                            "why": f"Already linked to {clash[0]}."})
            continue

        db.execute(text("""
            INSERT INTO asset_identity (asset_id, system, external_code, created_by)
            VALUES (:a, 'TELEMATICS', :c, :by)
        """), {"a": asset_id, "c": code, "by": actor})
        _activity(db, request, "ASSET_IDENTITY_LINKED", asset_id=asset_id,
                  payload={"system": "TELEMATICS", "external_code": code,
                           "via": "telematics queue"})
        linked.append({"external_code": code, "fleet_code": target[0]})

    db.commit()
    return {"ok": True, "linked": linked, "skipped": skipped}


# -------------------------------------------------------------- contractors
@router.get("/parties")
def list_parties(party_type: str = Query("ORGANISATION"),
                 q: str = Query(""),
                 db: Session = Depends(get_minehub_db)) -> list[dict]:
    where, params = ["party_type = :t", "status = 'ACTIVE'"], {"t": party_type.upper()}
    if q.strip():
        where.append("(legal_name ILIKE :q OR display_name ILIKE :q)")
        params["q"] = f"%{q.strip()}%"
    rows = db.execute(text(f"""
        SELECT party_id, legal_name, display_name, org_category, party_type
        FROM party WHERE {' AND '.join(where)}
        ORDER BY COALESCE(display_name, legal_name) LIMIT 100
    """), params).mappings().all()
    return [dict(r) for r in rows]


@router.post("/parties")
def create_party(request: Request, body: dict = Body(...),
                 db: Session = Depends(get_minehub_db)) -> dict:
    name = (body.get("legal_name") or "").strip()
    if not name:
        raise HTTPException(400, "Name is required.")
    party_type = (body.get("party_type") or "ORGANISATION").upper()
    row = db.execute(text("""
        INSERT INTO party (party_type, legal_name, display_name, org_category, phone, email, created_by)
        VALUES (:t, :n, :d, :c, :p, :e, :by) RETURNING party_id
    """), {
        "t": party_type, "n": name,
        "d": (body.get("display_name") or name).strip(),
        "c": body.get("org_category") or ("CONTRACTOR" if party_type == "ORGANISATION" else None),
        "p": body.get("phone") or None, "e": body.get("email") or None,
        "by": _actor(request),
    }).first()
    _activity(db, request, "PARTY_REGISTERED",
              payload={"party_id": row[0], "name": name, "party_type": party_type})
    db.commit()
    return {"ok": True, "party_id": row[0]}


# -------------------------------------------------------------- activity feed
@router.get("/activity")
def activity(limit: int = Query(100, le=500),
             db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Day-to-day platform activity, newest first.

    Read straight off the event log, so anything a module records shows up here
    without this endpoint being changed.
    """
    rows = db.execute(text("""
        SELECT e.event_id, e.event_type, e.occurred_at, e.recorded_by, e.source,
               e.payload, a.fleet_code
        FROM event e
        LEFT JOIN asset a ON a.asset_id = e.asset_id
        ORDER BY e.occurred_at DESC
        LIMIT :lim
    """), {"lim": limit}).mappings().all()
    return [dict(r) for r in rows]


@router.get("/locations")
def list_locations(db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Places a machine can belong to — site, pit, plant, workshop, stockyard."""
    rows = db.execute(text(
        "SELECT location_id, code, name, location_type, parent_id "
        "FROM location WHERE status = 'ACTIVE' ORDER BY location_type, name"
    )).mappings().all()
    return [dict(r) for r in rows]


@router.get("/plants")
def list_plants(db: Session = Depends(get_minehub_db)) -> list[dict]:
    """The SAP plants a machine can belong to, default first.

    `operators` is how many active people are posted to each. Added for the
    Manpower screen, whose plant selector is useless if it cannot say which
    plants have anybody: today all 211 workmen sit on 1200 and the other four
    plants would each silently return an empty screen. Machine callers ignore
    the field.
    """
    rows = db.execute(text(
        "SELECT p.plant_id, p.code, p.name, p.is_default, "
        "       count(o.operator_id) AS operators "
        "  FROM plant p "
        "  LEFT JOIN operator o ON o.plant_id = p.plant_id "
        "                      AND o.profile_status = 'ACTIVE' "
        " WHERE p.status = 'ACTIVE' "
        " GROUP BY p.plant_id, p.code, p.name, p.is_default "
        " ORDER BY p.is_default DESC, p.code"
    )).mappings().all()
    return [dict(r) for r in rows]


@router.get("/trades")
def list_trades(db: Session = Depends(get_minehub_db)) -> list[dict]:
    """The classified jobs a worker can hold, from the trade master.

    `people` is how many active workers currently hold each. The Manpower
    filter bar reads this rather than deriving its list from whichever rows
    happen to be loaded: a trade nobody holds today is still a real trade, and
    a bar built from the visible rows quietly changes shape as you filter.
    """
    rows = db.execute(text(
        "SELECT t.trade_id, t.code, t.name, t.trade_group, t.skill_class, "
        "       t.operates_equipment, count(o.operator_id) AS people "
        "  FROM trade t "
        "  LEFT JOIN operator o ON o.trade_id = t.trade_id "
        "                      AND o.profile_status = 'ACTIVE' "
        " WHERE t.status = 'ACTIVE' "
        " GROUP BY t.trade_id, t.code, t.name, t.trade_group, t.skill_class, "
        "          t.operates_equipment, t.sort_order "
        " ORDER BY t.sort_order, t.name"
    )).mappings().all()
    return [dict(r) for r in rows]


@router.get("/org-units")
def list_org_units(db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Departments, as SAP spells them."""
    rows = db.execute(text(
        "SELECT org_unit_id, code, name FROM org_unit WHERE status = 'ACTIVE' ORDER BY name"
    )).mappings().all()
    return [dict(r) for r in rows]


@router.post("/org-units")
def create_org_unit(request: Request, body: dict = Body(...),
                    db: Session = Depends(get_minehub_db)) -> dict:
    """Add a department, from wherever a department is being chosen.

    Not seeded from the employee master on purpose. That master says which
    department a *person* is paid under, which is a different question from
    which department answers for a machine — and a list arriving full of names
    nobody chose invites people to pick the nearest one rather than the right
    one. The mine builds this list as it meets it, the same as every other.
    """
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "A department needs a name.")

    existing = db.execute(text(
        "SELECT org_unit_id, code, name FROM org_unit WHERE lower(name) = lower(:n)"
    ), {"n": name}).mappings().first()
    if existing:
        return dict(existing)          # typing it twice should not create two

    base = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:28] or "DEPT"
    code, n = base, 1
    while db.execute(text("SELECT 1 FROM org_unit WHERE code = :c"), {"c": code}).first():
        n += 1
        code = f"{base}_{n}"

    row = db.execute(text(
        "INSERT INTO org_unit (code, name, created_by) VALUES (:c, :n, :by) "
        "RETURNING org_unit_id, code, name"
    ), {"c": code, "n": name, "by": _actor(request)}).mappings().first()

    _activity(db, request, "ORG_UNIT_ADDED", payload=dict(row))
    db.commit()
    return dict(row)


@router.post("/locations")
def create_location(request: Request, body: dict = Body(...),
                    db: Session = Depends(get_minehub_db)) -> dict:
    """Add a place, from wherever a place is being chosen.

    The site was the only location on file, so every machine was "at the mine" —
    true and useless. Pits, workshops and stockyards get added as people meet
    them, rather than waiting for someone to prepare a list in advance, which is
    the wait that sends people back to writing free text.
    """
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "A location needs a name.")

    kind = (body.get("location_type") or "PIT").upper()
    if kind not in LOCATION_TYPES:
        raise HTTPException(400, f"Location type must be one of {LOCATION_TYPES}.")

    # A code people can read, derived from the name, kept unique by suffix.
    base = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:24] or "LOC"
    code, n = base, 1
    while db.execute(text("SELECT 1 FROM location WHERE code = :c"), {"c": code}).first():
        n += 1
        code = f"{base}_{n}"

    row = db.execute(text(
        "INSERT INTO location (code, name, location_type, parent_id, status, created_by) "
        "VALUES (:code, :name, :kind, :parent, 'ACTIVE', :by) "
        "RETURNING location_id, code, name, location_type"
    ), {"code": code, "name": name, "kind": kind,
        "parent": body.get("parent_id"), "by": _actor(request)}).mappings().first()

    _activity(db, request, "LOCATION_ADDED", payload=dict(row))
    db.commit()
    return dict(row)


# ------------------------------------------------------------------ lookups
@router.get("/lookups")
def list_lookups(category: str = Query(...), q: str = Query(""),
                 db: Session = Depends(get_minehub_db)) -> list[dict]:
    """Suggestions for one field.

    Ordered by how often each has been chosen, so the values people actually use
    rise above the ones seeded and never picked. Alphabetical would bury them.
    """
    where = ["category = :c", "status = 'ACTIVE'"]
    params: dict = {"c": category.upper()}
    if q.strip():
        where.append("value ILIKE :q")
        params["q"] = f"%{q.strip()}%"
    rows = db.execute(text(
        f"SELECT lookup_id, value, usage_count, is_system FROM lookup "
        f"WHERE {' AND '.join(where)} ORDER BY usage_count DESC, value LIMIT 50"
    ), params).mappings().all()
    return [dict(r) for r in rows]


@router.post("/lookups")
def add_lookup(request: Request, body: dict = Body(...),
               db: Session = Depends(get_minehub_db)) -> dict:
    """Add a value a user could not find.

    Deliberately never refused. The aim is standardisation, not gatekeeping: if
    adding is hard, people type into a free-text field instead and the register
    fragments — which is exactly how the legacy driver master ended up recording
    equipment types that match nothing.
    """
    category = (body.get("category") or "").strip().upper()
    value = (body.get("value") or "").strip()
    if not category or not value:
        raise HTTPException(400, "Both a category and a value are required.")

    # Same value in a different case is the same value. Return the existing one
    # rather than creating a near-duplicate.
    existing = db.execute(text(
        "SELECT lookup_id, value FROM lookup WHERE category = :c AND lower(value) = lower(:v)"
    ), {"c": category, "v": value}).first()
    if existing:
        return {"ok": True, "lookup_id": existing[0], "value": existing[1], "existed": True}

    row = db.execute(text(
        "INSERT INTO lookup (category, value, created_by) VALUES (:c, :v, :by) "
        "RETURNING lookup_id, value"
    ), {"c": category, "v": value, "by": _actor(request)}).first()
    db.commit()
    return {"ok": True, "lookup_id": row[0], "value": row[1], "existed": False}


@router.post("/lookups/used")
def record_lookup_use(body: dict = Body(...),
                      db: Session = Depends(get_minehub_db)) -> dict:
    """Count a value as chosen, so the list learns what this mine uses."""
    pairs = body.get("values") or []
    for p in pairs:
        cat, val = (p.get("category") or "").upper(), (p.get("value") or "").strip()
        if cat and val:
            db.execute(text(
                "UPDATE lookup SET usage_count = usage_count + 1 "
                "WHERE category = :c AND lower(value) = lower(:v)"
            ), {"c": cat, "v": val})
    db.commit()
    return {"ok": True}


@router.post("/asset-types")
def create_asset_type(request: Request, body: dict = Body(...),
                      db: Session = Depends(get_minehub_db)) -> dict:
    """Add an equipment type that was not on the list.

    The thirteen seeded types came from the legacy master and will not cover
    everything the mine runs. Refusing to add would push whoever is registering
    into picking a near-enough type, which is worse than an extra row: a wrong
    type carries wrong rated figures into every capacity calculation.
    """
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "A name is required.")
    code = "".join(ch for ch in name.upper().replace(" ", "_") if ch.isalnum() or ch == "_")
    if not code:
        raise HTTPException(400, "The name must contain letters or numbers.")

    existing = db.execute(text(
        "SELECT asset_type_id, name FROM asset_type WHERE code = :c OR lower(name) = lower(:n)"
    ), {"c": code, "n": name}).first()
    if existing:
        return {"ok": True, "asset_type_id": existing[0], "name": existing[1], "existed": True}

    row = db.execute(text(
        "INSERT INTO asset_type (code, name, category, created_by) "
        "VALUES (:c, :n, :cat, :by) RETURNING asset_type_id, name"
    ), {"c": code, "n": name,
        "cat": (body.get("category") or "OTHER").upper(), "by": _actor(request)}).first()
    db.commit()
    return {"ok": True, "asset_type_id": row[0], "name": row[1], "existed": False}


# ── the labels the mine puts on machines ─────────────────────────────────────
#
# The daily pre-deployment sheet carries them already, typed into the machine
# names because there was nowhere else: "SANY 480 (EXCAVATOR) (NEW)", "Excavator
# Zaxis-220-8 (Crusher)", "Tata Hitachi 490-Geocore". A label inside a name
# cannot be filtered, cannot be counted, and has to be retyped identically by
# every person who makes a list — so it never is.

TONES = ("navy", "gold", "violet", "indigo", "teal", "rose",
         "amber", "sky", "emerald", "slate")


@router.get("/tags")
def list_tags(include_retired: bool = Query(True),
              db: Session = Depends(get_minehub_db)) -> list[dict]:
    """The catalogue, with how many machines carry each label.

    The count is what makes the screen honest. A label on nothing is either
    new or abandoned, and the mine cannot tell which without being told how
    many machines wear it.
    """
    rows = db.execute(text(f"""
        SELECT g.asset_tag_id, g.code, g.label, g.tone, g.note, g.is_active,
               g.created_by, g.created_at,
               count(l.asset_id)                                   AS machines,
               count(l.asset_id) FILTER (
                   WHERE a.status = 'IN_OPERATION')                AS in_operation
          FROM asset_tag g
          LEFT JOIN asset_tag_link l ON l.asset_tag_id = g.asset_tag_id
          LEFT JOIN asset a ON a.asset_id = l.asset_id
         {"" if include_retired else "WHERE g.is_active"}
         GROUP BY g.asset_tag_id
         ORDER BY g.is_active DESC, count(l.asset_id) DESC, g.label
    """)).mappings().all()
    return [dict(r) for r in rows]


@router.post("/tags")
def create_tag(request: Request, body: dict = Body(...),
               db: Session = Depends(get_minehub_db)) -> dict:
    """Add a label to the catalogue."""
    _require_manage(request, "add a label")

    label = (body.get("label") or "").strip()
    if not label:
        raise HTTPException(400, "A label needs a name.")
    if len(label) > 40:
        raise HTTPException(400, "A label's name is at most 40 characters.")

    # The code is derived rather than asked for. Two fields where one will do
    # is two chances to disagree, and nobody filling in "Eddy pump" has an
    # opinion about what its code should be.
    code = (body.get("code") or label).strip().upper()
    code = re.sub(r"[^A-Z0-9]+", "_", code).strip("_")[:24]
    if len(code) < 2:
        raise HTTPException(400, "That name has too few letters to make a code from.")

    tone = (body.get("tone") or "slate").lower()
    if tone not in TONES:
        raise HTTPException(400, f"'{tone}' is not one of the interface's colours.")

    existing = db.execute(text(
        "SELECT asset_tag_id, label, is_active FROM asset_tag WHERE code = :c"
    ), {"c": code}).mappings().first()
    if existing:
        # Including a retired one. Making a second NEW because the first was
        # retired is how a catalogue ends up with the duplicates it exists to
        # prevent.
        raise HTTPException(409, (
            f"'{existing['label']}' already uses that code"
            + ("; it is retired, so bring it back rather than making a second one."
               if not existing["is_active"] else ".")))

    row = db.execute(text("""
        INSERT INTO asset_tag (code, label, tone, note, created_by)
        VALUES (:c, :l, :t, :n, :by)
        RETURNING asset_tag_id, code, label, tone, note, is_active
    """), {"c": code, "l": label, "t": tone,
           "n": (body.get("note") or "").strip() or None,
           "by": _actor(request)}).mappings().first()
    _activity(db, request, "ASSET_TAG_CREATED", payload=dict(row))
    db.commit()
    return {**dict(row), "machines": 0, "in_operation": 0,
            "message": f"'{label}' can now be put on machines."}


@router.patch("/tags/{asset_tag_id}")
def update_tag(asset_tag_id: int, request: Request, body: dict = Body(...),
               db: Session = Depends(get_minehub_db)) -> dict:
    """Rename, recolour, or retire a label.

    Renaming corrects every machine carrying it at once, which is the whole
    reason the catalogue exists. Retiring takes it out of the picker and
    leaves the machines alone: a label is withdrawn from future use, not
    erased from the machines that already wear it.
    """
    _require_manage(request, "change a label")

    before = db.execute(text(
        "SELECT code, label, tone, note, is_active FROM asset_tag WHERE asset_tag_id = :id"
    ), {"id": asset_tag_id}).mappings().first()
    if not before:
        raise HTTPException(404, "That label is no longer in the catalogue.")

    label = body.get("label")
    tone = body.get("tone")
    if tone is not None and str(tone).lower() not in TONES:
        raise HTTPException(400, f"'{tone}' is not one of the interface's colours.")
    if label is not None and not str(label).strip():
        raise HTTPException(400, "A label needs a name.")

    row = db.execute(text("""
        UPDATE asset_tag
           SET label     = COALESCE(:l, label),
               tone      = COALESCE(:t, tone),
               note      = CASE WHEN :has_note THEN :n ELSE note END,
               is_active = COALESCE(CAST(:act AS boolean), is_active),
               updated_at = now()
         WHERE asset_tag_id = :id
        RETURNING asset_tag_id, code, label, tone, note, is_active
    """), {"l": str(label).strip() if label is not None else None,
           "t": str(tone).lower() if tone is not None else None,
           "has_note": "note" in body,
           "n": (body.get("note") or "").strip() or None,
           "act": body.get("is_active"), "id": asset_tag_id}).mappings().first()

    carried = db.execute(text(
        "SELECT count(*) FROM asset_tag_link WHERE asset_tag_id = :id"
    ), {"id": asset_tag_id}).scalar() or 0
    _activity(db, request, "ASSET_TAG_CHANGED",
              payload={"before": dict(before), "after": dict(row),
                       "machines": carried})
    db.commit()

    plural = "s" if carried != 1 else ""
    if before["is_active"] and not row["is_active"]:
        said = (f"'{row['label']}' is retired. "
                + (f"The {carried} machine{plural} carrying it "
                   f"{'keep' if carried != 1 else 'keeps'} it."
                   if carried else "No machine was carrying it."))
    elif not before["is_active"] and row["is_active"]:
        said = f"'{row['label']}' is back in the picker."
    elif before["label"] != row["label"]:
        said = (f"Renamed to '{row['label']}'"
                + (f" on {carried} machine{plural}." if carried else "."))
    else:
        said = f"'{row['label']}' updated."
    return {**dict(row), "machines": carried, "message": said}


@router.post("/assets/set-department")
def set_department_for_many(request: Request, body: dict = Body(...),
                            db: Session = Depends(get_minehub_db)) -> dict:
    """Put one department on every selected machine.

    WHY THIS EXISTS. A machine cannot go for approval without a department,
    and 63 of the 97 on the register have none -- the column was simply not in
    the spreadsheets the estate was imported from. Clearing that one machine
    at a time is sixty-three rounds of open, edit, scroll, pick, save, back,
    which is the job people give up on halfway and leave half-done, which is
    worse than not starting.

    IT IS A REAL EDIT, NOT A BULK WRITE. Department is a column on the machine,
    not a label hung off it, so every change here does exactly what saving the
    form does: bumps the version, writes a revision with the old and new value,
    and sends an approved record back to draft. A history with a hole in it
    where somebody used the fast path would be worse than no fast path.

    ONLY WHAT ACTUALLY MOVES. A machine already in that department is left
    alone rather than given a revision saying nothing changed, and `only_blank`
    protects the machines that already have a different one -- selecting forty
    rows to fill in the empty ones should not quietly reassign the eight that
    were already right.
    """
    _require_manage(request, "set the department on machines")

    ids = sorted({int(i) for i in (body.get("asset_ids") or []) if str(i).strip().isdigit()})
    if not ids:
        raise HTTPException(400, "Select at least one machine.")
    if len(ids) > 500:
        raise HTTPException(400, "That is more machines than the register holds.")

    raw = body.get("org_unit_id")
    if raw is None or str(raw).strip() == "":
        raise HTTPException(400, "Choose a department.")
    try:
        org_unit_id = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(400, "Choose a department.") from None

    unit = db.execute(text(
        "SELECT org_unit_id, name, status FROM org_unit WHERE org_unit_id = :u"
    ), {"u": org_unit_id}).mappings().first()
    if not unit:
        raise HTTPException(400, "No department with that id.")
    if unit["status"] != "ACTIVE":
        raise HTTPException(400, f"{unit['name']} is not an active department.")

    only_blank = bool(body.get("only_blank"))

    rows = db.execute(text(
        "SELECT asset_id, fleet_code, asset_ref, org_unit_id, version, approval_status "
        "  FROM asset WHERE asset_id IN :ids"
    ).bindparams(bindparam("ids", expanding=True)), {"ids": ids}).mappings().all()

    changed, skipped_same, skipped_set, reset = [], 0, 0, 0
    moves: dict[bool, list[dict]] = {True: [], False: []}
    audit: list[dict] = []
    for row in rows:
        if row["org_unit_id"] == org_unit_id:
            skipped_same += 1
            continue
        if only_blank and row["org_unit_id"] is not None:
            skipped_set += 1
            continue

        version = row["version"] + 1
        # The same rule the form obeys: what was approved is no longer what is
        # on file, so it goes back to draft.
        back_to_draft = row["approval_status"] == "APPROVED"
        if back_to_draft:
            reset += 1
        # Collected rather than sent: the two spellings of this UPDATE --
        # with and without the reset to draft -- become two statements for
        # the whole selection instead of one per machine.
        moves[back_to_draft].append(
            {"u": org_unit_id, "v": version, "a": row["asset_id"]})
        audit.append({"asset_id": row["asset_id"], "version": version,
                      "was": row["org_unit_id"]})
        changed.append(row["fleet_code"] or row["asset_ref"])

    for to_draft, batch in moves.items():
        if not batch:
            continue
        db.execute(text(
            "UPDATE asset SET org_unit_id = :u, version = :v"
            + (", approval_status = 'DRAFT', approved_by = NULL, approved_at = NULL"
               if to_draft else "")
            + " WHERE asset_id = :a"
        ), batch)

    # ── THE HISTORY IS WRITTEN AFTER THE CHANGE, NEVER BEFORE ──────────────
    # _revise SELECTs the machine as it stands and stores that as the
    # revision's snapshot. Called before the UPDATE it would file a row
    # LABELLED with the new version while HOLDING the old record -- blank
    # department, previous version, an approval status the machine no longer
    # has. Nothing would fail; the register would look right and the history
    # would quietly be wrong, and a revert reads the snapshot, so going back
    # to that version would restore the state it was supposed to replace.
    #
    # This is why these two stay one call per machine. The UPDATE above is
    # batched because a column write is the same work whoever asks for it; a
    # revision is a record of one change to one machine, and it has to be
    # taken after that machine has actually changed.
    for a in audit:
        _revise(db, request, a["asset_id"], a["version"], "UPDATED",
                {"org_unit_id": {"from": a["was"], "to": org_unit_id}},
                remarks="Department set for several machines at once.")
        _activity(db, request, "ASSET_UPDATED", asset_id=a["asset_id"],
                  payload={"version": a["version"], "fields": ["org_unit_id"],
                           "bulk": True})

    db.commit()

    n = len(changed)
    if n == 0:
        said = ("Nothing changed — "
                + ("they are all in that department already."
                   if skipped_same else "the ones you picked already have a department."))
    else:
        said = f"{n} machine{'' if n == 1 else 's'} moved to {unit['name']}."
        if skipped_same:
            said += f" {skipped_same} already there."
        if skipped_set:
            said += f" {skipped_set} left alone — they had a different one."
        if reset:
            said += (f" {reset} went back to draft, since what was approved is "
                     "no longer what is on file.")
    return {"ok": True, "changed": n, "machines": changed,
            "already": skipped_same, "left_alone": skipped_set,
            "back_to_draft": reset, "department": unit["name"], "message": said}


@router.post("/tags/apply")
def apply_tag_to_many(request: Request, body: dict = Body(...),
                      db: Session = Depends(get_minehub_db)) -> dict:
    """Put one label on, or take it off, every selected machine at once.

    Labels come in groups — every hired tipper, every machine on night shift —
    and opening forty rows one by one to tick the same chip is the job people
    gave up on. Each machine keeps its own trail entry, so the history reads
    the same as if it had been done by hand.
    """
    _require_manage(request, "label machines")
    code = str(body.get("code") or "").strip().upper()
    action = str(body.get("action") or "add").strip().lower()
    if action not in ("add", "remove"):
        raise HTTPException(400, "Say whether the label goes on (add) or comes off (remove).")
    ids = sorted({int(i) for i in (body.get("asset_ids") or []) if str(i).strip().isdigit()})
    if not ids:
        raise HTTPException(400, "Select at least one machine.")
    if len(ids) > 1000:
        raise HTTPException(400, "That is more machines than the register holds.")
    tag = db.execute(text(
        "SELECT asset_tag_id, label, is_active FROM asset_tag WHERE code = :c"
    ), {"c": code}).mappings().first()
    if not tag:
        raise HTTPException(400, f"No label with the code {code or '(blank)'}.")
    if action == "add" and not tag["is_active"]:
        raise HTTPException(400, f"{tag['label']} is retired — it can come off, but not go on.")

    if action == "add":
        changed = db.execute(text("""
            INSERT INTO asset_tag_link (asset_id, asset_tag_id, tagged_by)
            SELECT a.asset_id, :t, :by FROM asset a WHERE a.asset_id IN :ids
            ON CONFLICT DO NOTHING
            RETURNING asset_id
        """).bindparams(bindparam("ids", expanding=True)),
            {"t": tag["asset_tag_id"], "by": _actor(request), "ids": ids}).scalars().all()
    else:
        changed = db.execute(text("""
            DELETE FROM asset_tag_link
             WHERE asset_tag_id = :t AND asset_id IN :ids
            RETURNING asset_id
        """).bindparams(bindparam("ids", expanding=True)),
            {"t": tag["asset_tag_id"], "ids": ids}).scalars().all()

    for aid in changed:
        _activity(db, request, "ASSET_TAGGED", asset_id=aid,
                  payload={"added": [code] if action == "add" else [],
                           "removed": [code] if action == "remove" else [],
                           "bulk": True})
    db.commit()
    n, already = len(changed), len(ids) - len(changed)
    verb = "now" if action == "add" else "no longer"
    said = (f"{n} machine{'' if n == 1 else 's'} {verb} {tag['label']}."
            if n else f"Nothing changed — {'all' if len(ids) > 1 else 'it'} "
                      f"{'already carried' if action == 'add' else 'did not carry'} {tag['label']}.")
    if n and already:
        said += f" {already} {'already had' if action == 'add' else 'did not have'} it."
    return {"changed": changed, "unchanged": already, "message": said}


@router.put("/assets/{asset_id}/tags")
def set_asset_tags(asset_id: int, request: Request, body: dict = Body(...),
                   db: Session = Depends(get_minehub_db)) -> dict:
    """Say which labels a machine carries. The whole set, not one at a time.

    Sent as a set because that is what the screen knows: the user ticked and
    unticked until the chips read right, and replaying that as a stream of
    adds and removes invents an order of events that never happened and
    leaves the register in a state nobody chose if one of them fails.
    """
    _require_manage(request, "label a machine")

    held = db.execute(text(
        "SELECT fleet_code, asset_ref FROM asset WHERE asset_id = :id"
    ), {"id": asset_id}).mappings().first()
    if not held:
        raise HTTPException(404, "That machine is not on the register.")
    thing = held["fleet_code"] or held["asset_ref"] or "the machine"

    wanted = sorted({str(c).strip().upper() for c in (body.get("codes") or [])
                     if str(c).strip()})
    found = {r["code"]: r["asset_tag_id"] for r in db.execute(text(
        "SELECT asset_tag_id, code FROM asset_tag WHERE code = ANY(:c)"
    ), {"c": wanted or [""]}).mappings()}
    unknown = [c for c in wanted if c not in found]
    if unknown:
        raise HTTPException(400, f"No label with the code {', '.join(unknown)}.")

    was = set(db.execute(text("""
        SELECT g.code FROM asset_tag_link l JOIN asset_tag g USING (asset_tag_id)
         WHERE l.asset_id = :id
    """), {"id": asset_id}).scalars().all())

    db.execute(text("""
        DELETE FROM asset_tag_link
         WHERE asset_id = :id AND asset_tag_id <> ALL(:keep)
    """), {"id": asset_id, "keep": sorted(found.values()) or [0]})
    if found:
        db.execute(text("""
            INSERT INTO asset_tag_link (asset_id, asset_tag_id, tagged_by)
            SELECT :id, unnest(CAST(:ids AS bigint[])), :by
            ON CONFLICT DO NOTHING
        """), {"id": asset_id, "ids": sorted(found.values()), "by": _actor(request)})

    now = set(wanted)
    added, removed = sorted(now - was), sorted(was - now)
    if added or removed:
        _activity(db, request, "ASSET_TAGGED", asset_id=asset_id,
                  payload={"added": added, "removed": removed,
                           "now": sorted(now)})
    db.commit()

    rows = db.execute(text("""
        SELECT g.code, g.label, g.tone, g.is_active
          FROM asset_tag_link l JOIN asset_tag g USING (asset_tag_id)
         WHERE l.asset_id = :id ORDER BY g.label
    """), {"id": asset_id}).mappings().all()

    if not added and not removed:
        said = f"Nothing changed on {thing}."
    else:
        parts = []
        if added:
            parts.append("now " + ", ".join(added))
        if removed:
            parts.append("no longer " + ", ".join(removed))
        said = f"{thing} is " + " and ".join(parts) + "."
    return {"asset_id": asset_id, "tags": [dict(r) for r in rows],
            "added": added, "removed": removed, "message": said}


# ── the pre-deployment sheet ────────────────────────────────────────────────
#
# What the mine fills in before every shift. It writes through to
# availability_event, so the fleet board and the handover see the same facts —
@router.get("/predeployment/stages")
def predeployment_stages(db: Session = Depends(get_minehub_db)) -> dict:
    """Which stages the sheet carries, and what each one would bring with it.

    The counts travel with the list because the question anybody actually has
    when changing this is "how many machines does that add", and nobody should
    have to save it to find out.
    """
    counts = dict(db.execute(text(
        "SELECT status, count(*) FROM asset GROUP BY status")).all())
    rows = stages.all_stages(db)
    return {
        # Read from the master rather than a written-down list: a stage the
        # mine adds tomorrow appears here without anybody editing this file,
        # which is the entire point of migration 206.
        "stages": [{"code": r["code"], "label": r["label"],
                    "machines": int(counts.get(r["code"], 0) or 0),
                    "on_sheet": r["on_sheet"],
                    "retired": not r["can_deploy"]}
                   for r in rows if r["is_active"]],
        "on_sheet_now": sum(int(counts.get(r["code"], 0) or 0)
                            for r in rows if r["on_sheet"]),
        "in_register": sum(int(v or 0) for v in counts.values()),
    }


@router.put("/predeployment/stages")
def set_predeployment_stages(request: Request, body: dict = Body(...),
                             db: Session = Depends(get_minehub_db)) -> dict:
    """Change which stages the sheet carries."""
    _require_manage(request, "change which stages the pre-deployment sheet carries")

    known = {r["code"]: r for r in stages.all_stages(db)}
    picked = [str(x).strip().upper() for x in (body.get("stages") or [])]
    unknown = [x for x in picked if x not in known]
    if unknown:
        raise HTTPException(400, f"Not a stage a machine can be in: "
                                 f"{', '.join(unknown)}.")
    if not picked:
        raise HTTPException(400, "The sheet has to carry at least one stage. "
                                 "With none it would show nothing, which reads "
                                 "as a quiet day rather than a broken setting.")
    gone = [x for x in picked if not known[x]["can_deploy"]]
    if gone:
        raise HTTPException(400, (
            f"{known[gone[0]]['label']} means the machine is not coming to "
            "work, so the sheet would be asking the mine to declare a status "
            "for it. Change that on the stage itself if the mine disagrees."))

    was = ",".join(c for c, r in known.items() if r["on_sheet"])
    db.execute(text("UPDATE asset_stage SET on_sheet = (code = ANY(:picked)), "
                    "updated_by = :by, updated_at = now() "
                    "WHERE on_sheet IS DISTINCT FROM (code = ANY(:picked))"),
               {"picked": picked, "by": _actor(request)})
    now = ",".join(sorted(set(picked), key=lambda c: known[c]["sort_order"]))
    _activity(db, request, "PREDEPLOYMENT_STAGES_CHANGED",
              payload={"from": was, "to": now})
    db.commit()

    counts = dict(db.execute(text(
        "SELECT status, count(*) FROM asset GROUP BY status")).all())
    total = sum(int(counts.get(c, 0) or 0) for c in picked)
    return {"ok": True, "stages": now, "machines": total,
            "message": f"The sheet now carries {total} machines."}


# ── the stage list itself ──────────────────────────────────────────────────
STAGE_PERMISSION = "platform.asset.stage"


def _require_stage_admin(request: Request, what: str) -> None:
    """Editing the list of stages is a heavier right than moving a machine
    between them: a switch set wrong here quietly changes what every
    production figure on the dashboard counts."""
    if STAGE_PERMISSION not in (getattr(request.state, "permissions", None) or set()):
        raise HTTPException(403, (
            f"You do not have the right to {what}. Changing what a stage means "
            "affects every screen that counts machines, so it sits with the "
            "Equipment Approver role. An Access Manager can add it."))


# The switches a stage carries, and the question each one answers. Named here
# so the screen can label them without the words being written twice.
STAGE_FLAGS = {
    "in_fleet": "Counts in the fleet",
    "in_service": "Counts as in service",
    "on_sheet": "On the pre-deployment sheet",
    "can_deploy": "Can be sent to work",
    "expects_return": "Expects to come back",
    "needs_dispose_right": "Needs the write-off right",
}


@router.get("/stages")
def list_stages(db: Session = Depends(get_minehub_db)) -> dict:
    """The stage list with its switches, and how many machines are in each."""
    counts = dict(db.execute(text(
        "SELECT status, count(*) FROM asset GROUP BY status")).all())
    rows = stages.all_stages(db)
    for r in rows:
        r["machines"] = int(counts.get(r["code"], 0) or 0)
    return {"stages": rows, "flags": STAGE_FLAGS,
            "in_register": sum(int(v or 0) for v in counts.values())}


@router.post("/stages")
def add_stage(request: Request, body: dict = Body(...),
              db: Session = Depends(get_minehub_db)) -> dict:
    """Add a stage the mine needs and the eight seeded ones do not cover."""
    _require_stage_admin(request, "add a stage")

    # Any run of characters that cannot be in a code becomes one underscore.
    # It replaced spaces only, so "De-hired" typed on the register form arrived
    # as DE-HIRED and was refused for a hyphen the person never thought about.
    code = re.sub(r"[^A-Z0-9]+", "_",
                  str(body.get("code") or "").strip().upper()).strip("_")
    label = str(body.get("label") or "").strip()
    if not code or not label:
        raise HTTPException(400, "A stage needs a code and a name.")
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,29}", code):
        raise HTTPException(400, (
            "The code is what every machine and every history row will store, "
            "so it has to be letters, digits and underscores — like DE_HIRED."))

    flags = {k: bool(body.get(k, False)) for k in STAGE_FLAGS}
    # The same two rules the table enforces, said in words here so the screen
    # gets a sentence rather than a constraint name.
    if flags["on_sheet"] and not flags["can_deploy"]:
        raise HTTPException(400, (
            "A stage cannot be on the sheet unless a machine in it can be sent "
            "to work — the sheet would be asking about a machine that is not "
            "coming in."))
    if flags["in_service"] and not flags["in_fleet"]:
        raise HTTPException(400, (
            "A stage cannot count as in service unless it counts in the fleet."))

    try:
        row = db.execute(text("""
            INSERT INTO asset_stage (code, label, sort_order, in_fleet,
                                     in_service, on_sheet, can_deploy,
                                     expects_return, needs_dispose_right,
                                     is_system, created_by, updated_by)
            VALUES (:code, :label, :sort, :in_fleet, :in_service, :on_sheet,
                    :can_deploy, :expects_return, :needs_dispose_right,
                    FALSE, :by, :by)
            RETURNING stage_id
        """), {"code": code, "label": label,
               "sort": int(body.get("sort_order") or 100),
               "by": _actor(request), **flags}).scalar()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"There is already a stage with the code {code}.")

    _activity(db, request, "ASSET_STAGE_ADDED",
              payload={"code": code, "label": label, **flags})
    db.commit()
    return {"ok": True, "stage_id": row, "code": code,
            "message": f"{label} is now a stage a machine can be in."}


@router.put("/stages/{stage_id}")
def update_stage(stage_id: int, request: Request, body: dict = Body(...),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """Rename a stage, reorder it, or change what it means."""
    _require_stage_admin(request, "change a stage")

    was = db.execute(text("SELECT * FROM asset_stage WHERE stage_id = :id"),
                     {"id": stage_id}).mappings().first()
    if not was:
        raise HTTPException(404, "No such stage.")

    fields, params = [], {"id": stage_id, "by": _actor(request)}
    if "label" in body:
        label = str(body["label"] or "").strip()
        if not label:
            raise HTTPException(400, "A stage needs a name.")
        fields.append("label = :label"); params["label"] = label
    if "sort_order" in body:
        fields.append("sort_order = :sort")
        params["sort"] = int(body.get("sort_order") or 100)
    for k in STAGE_FLAGS:
        if k in body:
            fields.append(f"{k} = :{k}"); params[k] = bool(body[k])
    if "is_active" in body:
        active = bool(body["is_active"])
        if not active:
            # A seeded stage is never deleted and should not be switchable off
            # while machines are standing in it: the register would be holding
            # a stage its own list says is not a stage.
            held = db.execute(text("SELECT count(*) FROM asset WHERE status = :c"),
                              {"c": was["code"]}).scalar()
            if held:
                raise HTTPException(400, (
                    f"{held} machine(s) are in {was['label']} right now. Move "
                    "them to another stage first, then retire this one."))
        fields.append("is_active = :is_active"); params["is_active"] = active

    if not fields:
        return {"ok": True, "message": "Nothing to change."}

    after = {**{k: params.get(k, was[k]) for k in STAGE_FLAGS}}
    if after["on_sheet"] and not after["can_deploy"]:
        raise HTTPException(400, (
            "A stage cannot be on the sheet unless a machine in it can be sent "
            "to work."))
    if after["in_service"] and not after["in_fleet"]:
        raise HTTPException(400, (
            "A stage cannot count as in service unless it counts in the fleet."))

    db.execute(text(f"UPDATE asset_stage SET {', '.join(fields)}, "
                    "updated_by = :by, updated_at = now() WHERE stage_id = :id"),
               params)
    _activity(db, request, "ASSET_STAGE_CHANGED",
              payload={"code": was["code"],
                       "changed": {k: v for k, v in params.items()
                                   if k not in ("id", "by")}})
    db.commit()
    return {"ok": True, "message": f"{params.get('label', was['label'])} saved."}


@router.get("/stages/summary")
def stage_summary(db: Session = Depends(get_minehub_db)) -> dict:
    """Every machine counted by the stage it is in, and by class within it.

    One compact answer to "what has the mine got, and what is it doing" —
    which until now took the Equipment register, the pre-deployment sheet and
    a filter to work out.
    """
    rows = db.execute(text("""
        SELECT s.code, s.label, s.sort_order, s.in_fleet, s.in_service,
               s.on_sheet, s.can_deploy,
               count(a.asset_id)                              AS machines,
               -- The register says OWN, not OWNED. Hired is counted by name
               -- and owned is everything else, so a machine with no ownership
               -- recorded is counted as the mine's rather than vanishing from
               -- both columns and making the row not add up.
               count(a.asset_id) FILTER (WHERE a.ownership IS DISTINCT FROM 'HIRED')
                                                              AS owned,
               count(a.asset_id) FILTER (WHERE a.ownership = 'HIRED')  AS hired
          FROM asset_stage s
          LEFT JOIN asset a ON a.status = s.code
         WHERE s.is_active
         GROUP BY s.code, s.label, s.sort_order, s.in_fleet, s.in_service,
                  s.on_sheet, s.can_deploy
         ORDER BY s.sort_order
    """)).mappings().all()

    by_class = db.execute(text("""
        SELECT COALESCE(t.name, 'Unclassified') AS type_name, a.status,
               count(*) AS machines
          FROM asset a
          LEFT JOIN asset_type t ON t.asset_type_id = a.asset_type_id
         GROUP BY 1, 2
         ORDER BY 1
    """)).mappings().all()

    classes: dict[str, dict] = {}
    for r in by_class:
        c = classes.setdefault(r["type_name"], {"type_name": r["type_name"],
                                                "total": 0, "by_stage": {}})
        c["total"] += int(r["machines"])
        c["by_stage"][r["status"]] = int(r["machines"])

    out = [dict(r) for r in rows]
    return {
        "stages": out,
        "classes": sorted(classes.values(), key=lambda c: -c["total"]),
        "total": sum(r["machines"] for r in out),
        # The three numbers worth reading first.
        "in_fleet": sum(r["machines"] for r in out if r["in_fleet"]),
        "in_service": sum(r["machines"] for r in out if r["in_service"]),
        "on_sheet": sum(r["machines"] for r in out if r["on_sheet"]),
    }


# see app/services/predeployment.py for why it does not get a table of its own.

@router.get("/predeployment")
def predeployment_sheet(day: str = Query(""),
                        shift: str = Query(""),
                        db: Session = Depends(get_minehub_db)) -> dict:
    """Every machine in service, with what it was last declared to be."""
    try:
        on = date.fromisoformat(day) if day else date.today()
    except ValueError:
        raise HTTPException(400, f"{day!r} is not a date I can read.")
    return predeployment.sheet(db, day=on, shift_code=(shift or None))


# ── the Equipment Availability board ────────────────────────────────────────
# The same sheet, read as a management question. It does not get an endpoint
# of its own because it has data of its own -- it has none -- but because the
# ranking and the ratios belong on the server with the counting, so the board,
# the sheet and the Excel cannot drift.
@router.get("/equipment-availability")
def equipment_availability(day: str = Query(""),
                           shift: str = Query(""),
                           db: Session = Depends(get_minehub_db)) -> dict:
    """Fleet availability for a day and shift, with what is stopping the rest."""
    try:
        on = date.fromisoformat(day) if day else date.today()
    except ValueError:
        raise HTTPException(400, f"{day!r} is not a date I can read.")
    return equipment_availability_svc.board(db, day=on, shift_code=(shift or None))


def _declared_at(body: dict) -> datetime | None:
    """When the machine actually went down, if the sheet says.

    Refused rather than nudged: a time in the future is a typo, and one more
    than a week back on a sheet that is filled in daily is far more likely to
    be a mistyped date than a machine nobody mentioned for eight days.
    """
    raw = (body.get("started_at") or "").strip()
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        raise HTTPException(400, "That is not a date and time I can read.")
    if when.tzinfo is None:
        when = when.astimezone()
    now = datetime.now(when.tzinfo)
    if when > now:
        raise HTTPException(400, "A machine cannot have broken down in the "
                                 "future. Give the time it actually stopped.")
    if (now - when).days > 7:
        raise HTTPException(400, (
            f"{when.strftime('%d %b %Y %H:%M')} is more than a week ago. If "
            "that is right, record it against the day it happened; if it is a "
            "mistyped date, this is the message that catches it."))
    return when


@router.post("/predeployment/declare")
def predeployment_declare(request: Request,
                          body: dict = Body(...),
                          db: Session = Depends(get_minehub_db)) -> dict:
    """Say what one machine is, for a given day."""
    try:
        asset_id = int(body.get("asset_id") or 0)
    except (TypeError, ValueError):
        asset_id = 0
    if not asset_id:
        raise HTTPException(400, "Which machine? No asset_id was sent.")

    said = str(body.get("declaration") or "").upper()
    if said not in predeployment.DECLARATIONS:
        known = ", ".join(sorted(predeployment.DECLARATIONS))
        raise HTTPException(400, f"{said or 'nothing'} is not a status this "
                                 f"sheet records. It takes one of: {known}.")

    try:
        on = date.fromisoformat(body["day"]) if body.get("day") else date.today()
    except ValueError:
        raise HTTPException(400, f"{body.get('day')!r} is not a date I can read.")

    # A breakdown with no reason is the row everybody argues about at 7am.
    reason = str(body.get("reason") or "").strip()[:200]
    if said in (predeployment.RUNNING_BD, predeployment.LONG_BD) and not reason:
        raise HTTPException(400, "A breakdown needs a reason — what is wrong "
                                 "with it? That line is what the workshop reads.")

    try:
        out = predeployment.declare(db, asset_id=asset_id, declaration=said,
                                    started_at=_declared_at(body),
                                    reason=reason, day=on, who=_actor(request))
    except predeployment.NotInService as why:
        raise HTTPException(409, str(why))
    except predeployment.HeldElsewhere as why:
        # The row that closed this sheet's own episode has to go back: the
        # declaration did not happen, and leaving it half-applied would take
        # the machine off the sheet without putting it anywhere.
        db.rollback()
        raise HTTPException(409, str(why))
    except LookupError as why:
        raise HTTPException(404, str(why))
    if out["changed"]:
        _activity(db, request, "EQUIPMENT_DECLARED", asset_id=asset_id,
                  payload={"declaration": said, "reason": reason,
                           "day": on.isoformat()})
    db.commit()
    return out


@router.post("/predeployment/declare-many")
def predeployment_declare_many(request: Request,
                               body: dict = Body(...),
                               db: Session = Depends(get_minehub_db)) -> dict:
    """Say the same thing about several machines at once.

    The morning's work is mostly one word repeated: thirty machines are ready
    and the same four are still broken. Declaring them one at a time is thirty
    clicks to record the fact that nothing changed, which is how a sheet ends
    up half-confirmed and nobody can tell which half.
    """
    raw = body.get("asset_ids")
    if not isinstance(raw, list) or not raw:
        raise HTTPException(400, "Which machines? No asset_ids were sent.")

    ids: list[int] = []
    for v in raw:
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise HTTPException(400, f"{v!r} is not a machine id.")
        if n and n not in ids:
            ids.append(n)
    if not ids:
        raise HTTPException(400, "Which machines? No asset_ids were sent.")
    # The sheet holds 97 machines. A request for a thousand is a bug or a
    # script, and either way it should not hold a write transaction open over
    # every row in the table.
    if len(ids) > 250:
        raise HTTPException(400, f"{len(ids)} machines in one go is more than "
                                 f"this sheet has. Select fewer.")

    said = str(body.get("declaration") or "").upper()
    if said not in predeployment.DECLARATIONS:
        known = ", ".join(sorted(predeployment.DECLARATIONS))
        raise HTTPException(400, f"{said or 'nothing'} is not a status this "
                                 f"sheet records. It takes one of: {known}.")

    try:
        on = date.fromisoformat(body["day"]) if body.get("day") else date.today()
    except ValueError:
        raise HTTPException(400, f"{body.get('day')!r} is not a date I can read.")

    reason = str(body.get("reason") or "").strip()[:200]
    if said in (predeployment.RUNNING_BD, predeployment.LONG_BD) and not reason:
        raise HTTPException(400, "A breakdown needs a reason — what is wrong "
                                 "with them? That line is what the workshop "
                                 "reads.")

    out = predeployment.declare_many(db, asset_ids=ids, declaration=said,
                                     started_at=_declared_at(body),
                                     reason=reason, day=on,
                                     who=_actor(request))
    for asset_id in out["done"]:
        _activity(db, request, "EQUIPMENT_DECLARED", asset_id=asset_id,
                  payload={"declaration": said, "reason": reason,
                           "day": on.isoformat(), "batch": len(ids)})
    db.commit()
    return out


@router.get("/predeployment/export")
def predeployment_export(day: str = Query(""),
                         shift: str = Query(""),
                         db: Session = Depends(get_minehub_db)):
    """The sheet as the mine has always had it: one spreadsheet, one shift.

    The screen replaces the typing, not the paper trail. The pre-deployment
    sheet is circulated, printed and filed, so the export keeps the shape the
    mine already reads — tippers, then machines, availability then breakdowns
    then hire, with the four summary boxes at the foot.
    """
    try:
        on = date.fromisoformat(day) if day else date.today()
    except ValueError:
        raise HTTPException(400, f"{day!r} is not a date I can read.")

    data = predeployment.sheet(db, day=on, shift_code=(shift or None))
    stream = predeployment.to_xlsx(data)
    name = f"pre-deployment-{on.isoformat()}"
    if shift:
        name += f"-shift-{shift.lower()}"
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument."
                   "spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})
