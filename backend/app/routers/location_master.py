"""The Location Master screen: one list of places, for every form.

PHASE 1. These endpoints read and maintain minehub.location, its aliases, and
the map saying which rows of the two older masters are the same ground. They
repoint nothing -- the excavation plan still writes mine_face.face_no and the
ROM screens still write mines_rom_location.location_id. What changes is that
there is now one place to see every location the mine works, and one rule
stopping a second record for a place that already has one.

── PERMISSIONS ARE THE FACES SCREEN'S ──────────────────────────────────────
Reading needs plan.view and writing needs plan.excavation.edit, because this
screen IS the Faces screen grown up, and the person who maintained the face
list is the person who maintains this. A permission of its own would have to
be granted to somebody before the screen worked at all, and nothing about
Phase 1 is worth a migration to the roles tables.

── EVERY WRITE IS ONE TRANSACTION ──────────────────────────────────────────
Confirming a link writes the link AND the alias that makes the wording
resolve next time. Half of that is worse than neither: a link with no alias
means the next upload asks the same question again, and an alias with no link
means a form resolves to a location nothing has agreed on.
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import location_master as LM

router = APIRouter(prefix="/api/location-master", tags=["Location Master"])

VIEW = "plan.view"
EDIT = "plan.excavation.edit"


def _perms(request: Request) -> set:
    return getattr(request.state, "permissions", None) or set()


def _require(request: Request, perm: str, what: str) -> None:
    if perm not in _perms(request):
        raise HTTPException(403, f"You do not have permission to {what}.")


def _actor(request: Request) -> str:
    return str(getattr(request.state, "emp_id", "") or "unknown")[:32]


@router.get("/list", summary="Every location, its wordings, and what is not on it yet")
def list_master(request: Request,
                include_inactive: bool = Query(True),
                db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, VIEW, "read the location master")
    locs = LM.locations(db, include_inactive=include_inactive)
    up = LM.unplaced(db)
    return {
        "locations": locs,
        "count": len(locs),
        "aliases": LM.aliases(db),
        "unplaced": up,
        "unplaced_count": len(up),
        "placed": LM.placed(db),
        "types": list(LM.LOCATION_TYPES),
        "face_kinds": list(LM.FACE_KINDS),
        "may_edit": EDIT in _perms(request),
    }


@router.put("/location", summary="Add a place, or correct one")
def save_location(request: Request, body: dict = Body(...),
                  db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, EDIT, "maintain the location master")
    who = _actor(request)
    loc_id = body.get("location_id")

    name = str(body.get("name", "")).strip()
    ltype = str(body.get("location_type", "")).strip().upper()
    face_kind = (str(body.get("face_kind", "")).strip().upper() or None)
    note = (str(body.get("note", "")).strip() or None)
    status = str(body.get("status", "ACTIVE")).strip().upper()
    parent_id = body.get("parent_id") or None
    rl = body.get("rl_metres")

    if status not in ("ACTIVE", "INACTIVE", "EXHAUSTED"):
        raise HTTPException(400, "A location is ACTIVE, INACTIVE or EXHAUSTED.")

    # ── a new place ──────────────────────────────────────────────────────
    if not loc_id:
        try:
            new_id = LM.create_location(
                db, name, ltype, who, code=body.get("code") or None,
                parent_id=parent_id, face_kind=face_kind, rl_metres=rl,
                note=note)
        except ValueError as e:
            # 409, not 400: the request was well formed, the place exists.
            raise HTTPException(409, str(e)) from e
        db.commit()
        return {"location_id": new_id, "created": True, "saved_by": who}

    # ── an existing one ──────────────────────────────────────────────────
    if ltype not in LM.LOCATION_TYPES:
        raise HTTPException(400, f"'{ltype}' is not a location type.")
    if face_kind and face_kind not in LM.FACE_KINDS:
        raise HTTPException(400, f"'{face_kind}' is not ORE, OB or ORE_OB.")
    if not name:
        raise HTTPException(400, "A location needs a name.")

    # Renaming onto another place's name is the duplicate this list exists to
    # stop, so it is refused by NORMALISED name rather than by exact text.
    from app.services.mine_face_resolve import normalise
    key = normalise(name)
    clash = next((r[0] for r in db.execute(text(
        "SELECT location_id, name FROM minehub.location WHERE location_id <> :i"),
        {"i": loc_id}).all() if normalise(r[1]) == key), None)
    if clash:
        raise HTTPException(
            409, f"Location {clash} is already that place. Two records for "
                 "one place is what this list exists to stop.")

    db.execute(text("""
        UPDATE minehub.location
           SET name = :n, location_type = :t, parent_id = :p,
               face_kind = :fk, rl_metres = :rl, status = :s, note = :note,
               updated_at = now()
         WHERE location_id = :i
    """), {"n": name[:120], "t": ltype, "p": parent_id, "fk": face_kind,
           "rl": rl, "s": status, "note": note, "i": loc_id})
    LM.remember(db, name, int(loc_id), who)
    db.commit()
    return {"location_id": int(loc_id), "created": False, "saved_by": who}


@router.put("/link", summary="Say that a face or ROM location IS a location")
def save_link(request: Request, body: dict = Body(...),
              db: Session = Depends(get_minehub_db)) -> dict:
    """Place a source row onto the master.

    `location_id` points it at a place that exists -- the merge. Omit it and
    give `new_name`/`new_type` instead to give the source row a place of its
    own, for the many faces that are genuinely not any existing location.
    """
    _require(request, EDIT, "maintain the location master")
    who = _actor(request)
    src = str(body.get("source_table", "")).strip()
    try:
        sid = int(body.get("source_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Which row is being placed?")

    loc_id = body.get("location_id")
    try:
        if not loc_id:
            loc_id = LM.create_location(
                db,
                str(body.get("new_name", "")).strip(),
                str(body.get("new_type", "FACE")).strip().upper(), who,
                parent_id=body.get("parent_id") or None,
                face_kind=(str(body.get("face_kind", "")).strip().upper()
                           or None),
                note=body.get("note") or None)
        out = LM.link(db, src, sid, int(loc_id), who,
                      note=body.get("note") or None)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return {**out, "placed_by": who}


@router.delete("/link", summary="Un-place a source row")
def drop_link(request: Request,
              source_table: str = Query(...), source_id: int = Query(...),
              db: Session = Depends(get_minehub_db)) -> dict:
    """Undo a placement.

    The alias is left alone deliberately -- the wording still means that place
    even if the mapping was wrong about which source row it came from, and
    removing it would make the next upload ask again.

    The rows that were repointed when the face was placed go back to NULL in
    the same transaction. Leaving them set would be the worse half of a
    half-undone change: the link says nobody has decided, while 1,737 rows go
    on naming a place.
    """
    _require(request, EDIT, "maintain the location master")
    n = db.execute(text(
        "DELETE FROM minehub.location_source_link "
        "WHERE source_table = :t AND source_id = :i"),
        {"t": source_table, "i": source_id}).rowcount
    rows = (LM.refill_source_rows(db, source_table, source_id, None)
            if n else {})
    db.commit()
    return {"removed": n, "rows_repointed": rows}


@router.put("/alias", summary="Remember a wording for a place")
def save_alias(request: Request, body: dict = Body(...),
               db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, EDIT, "maintain the location master")
    who = _actor(request)
    try:
        loc_id = int(body.get("location_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Which place does this wording mean?")
    if db.execute(text("SELECT 1 FROM minehub.location WHERE location_id = :i"),
                  {"i": loc_id}).scalar() is None:
        raise HTTPException(400, f"Location {loc_id} is not on the master.")
    try:
        key = LM.remember(db, str(body.get("alias_text", "")), loc_id, who,
                          first_seen_in=body.get("first_seen_in") or None)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    db.commit()
    return {"alias_norm": key, "location_id": loc_id, "saved_by": who}


@router.delete("/alias", summary="Forget a wording")
def drop_alias(request: Request, alias_norm: str = Query(...),
               db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, EDIT, "maintain the location master")
    n = db.execute(text("DELETE FROM minehub.location_alias "
                        "WHERE alias_norm = :k"), {"k": alias_norm}).rowcount
    db.commit()
    return {"removed": n}
