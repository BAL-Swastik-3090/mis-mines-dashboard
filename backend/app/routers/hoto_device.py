"""The endpoints a tablet talks to.

── WHY THESE ARE SEPARATE FROM THE REST OF /api/hoto ────────────────────────
Everything under `/api/hoto` is behind the session middleware, which refuses a
request with no cookie before any handler runs. A tablet has no cookie and
should not have one. The weighbridge agent faced exactly this and the answer
there was one exempt path whose handler authenticates its own token
(`/api/weighbridge/readings`, see main.py) -- so this follows it rather than
teaching the middleware a second kind of principal.

The exemption is narrow on purpose. These four endpoints are everything a
device may do, and the dashboard's own HOTO endpoints -- the register, the
board, the defect queue, the template editor -- are untouched and still behind
the session check. A stolen device token can file handovers; it cannot read the
operator register, see the fleet's defects, or edit a checklist.

── THE ACTOR ON A DEVICE CAPTURE IS THE OPERATOR, NOT THE TABLET ────────────
A defect raised from a handover is attributed to the person who found it, which
is what makes it answerable. The tablet is recorded too -- `hoto_session
.device_id` -- but "TAB-01 reported the brakes NOT OK" is not something a
supervisor can go and ask about.
"""
from __future__ import annotations

from fastapi import (APIRouter, Depends, File, Form, Header, HTTPException,
                     Request, UploadFile)
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import hoto_capture as cap
from app.services import hoto_devices as dev
from app.services import hoto_masters as svc
from app.services import hoto_photos as pho
from app.services import hoto_app as appr
from fastapi.responses import FileResponse

# What a tablet sends is checked before any of it reaches the database
# (schemas/hoto_capture_input.py), and what the database still refuses is
# answered as a 422 rather than a 500 -- see _refused_value below.
import logging
from fastapi import Response
from sqlalchemy.exc import DataError, IntegrityError
from app.schemas import hoto_capture_input as inp

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/hoto/device", tags=["HOTO device"])


@router.get("/app/{rid}")
def app_by_link(rid: str, exp: int = 0, sig: str = ""):
    """The tablet app, by a signed link from the dashboard (its QR code).

    Under this prefix because a phone being set up has no session and no
    device token yet. Nothing is served without a signature from this server's
    key that has not expired -- see services/hoto_app.py."""
    try:
        appr.check_link(rid, exp, sig)
        path, name = appr.file_for(rid)
    except appr.AppError as e:
        raise HTTPException(e.status, {"message": e.problems[0]})
    return FileResponse(path, filename=name,
                        media_type="application/vnd.android.package-archive")


def _device(x_hoto_device: str | None = Header(default=None),
            db: Session = Depends(get_minehub_db)) -> dict:
    """The enrolled tablet making this request.

    Also puts a time limit on every statement the request runs, before the
    first one. FastAPI hands this dependency and the handler the same session,
    so the limit covers the handler's work too, not just the key check."""
    dev.limit_device_request(db)
    try:
        return dev.authenticate(db, x_hoto_device)
    except dev.DeviceError as e:
        raise HTTPException(e.status, {"message": "This device is not allowed.",
                                       "problems": e.problems})


@router.post("/hello")
def hello(request: Request, app_version: str | None = Form(default=None),
          device: dict = Depends(_device),
          db: Session = Depends(get_minehub_db)) -> dict:
    """Check a token and say who the tablet is.

    The first thing the app calls after enrolment, so somebody standing next to
    the tablet finds out the token is wrong THEN, rather than when a handover
    fails to send at the end of a shift.
    """
    dev.seen(db, device["device_id"], app_version)
    # The tracking settings travel on every hello, so a change made in the
    # dashboard reaches the device without anyone touching the device.
    settings = dev.tracking_settings(db, device["device_id"])
    return {"device_code": device["device_code"], "label": device["label"],
            "profile": device["profile"],
            **settings,
            # The device obeys this: a COMPANY tablet never carries an operator
            # between captures. Sent rather than hardcoded so the mine can
            # change a tablet's profile without a release.
            "may_inherit_identity": device["profile"] == "PERSONAL",
            "server_time": __import__("datetime").datetime.now().astimezone().isoformat()}


@router.get("/sync")
def device_sync(response: Response, device: dict = Depends(_device),
                db: Session = Depends(get_minehub_db)) -> dict:
    """The masters this tablet caches.

    Scoped to the device's plant when it has one: a tablet at Kaliapani has no
    business holding another plant's operator register, and a smaller bundle
    also syncs through a shorter window of signal. A tablet with no plant is
    sent no operators at all until the office sets one (sync_bundle).
    """
    bundle = svc.sync_bundle(db, plant_id=device.get("plant_id"), for_device=True)
    dev.seen(db, device["device_id"], synced=True)
    # Names and employee numbers. Nothing between here and the tablet -- a
    # proxy, a cache on the phone -- has any reason to keep a copy.
    response.headers["Cache-Control"] = "no-store"
    return bundle


# ── when the database refuses a value ────────────────────────────────────────

#: The Postgres errors that mean "this value can never be stored", beyond the
#: DataError family (wrong type, too long, out of range): a NOT NULL, a
#: foreign key, a CHECK. Sending the same record again gets the same answer
#: for ever, so the tablet must be told it was refused, not to retry.
#:
#: A UNIQUE violation (23505) is deliberately NOT here. On these endpoints it
#: is two copies of one retry arriving at once, and the 500 it produces is
#: what makes the tablet send it again -- and the second attempt finds the
#: first and returns it as a replay.
_REFUSED_STATES = {"23502", "23503", "23514"}


def _refused_value(e: Exception) -> bool:
    if isinstance(e, DataError):
        return True
    return (isinstance(e, IntegrityError)
            and getattr(e.orig, "sqlstate", None) in _REFUSED_STATES)


def _refused_by_database(db: Session, e: Exception, what: str,
                         message: str) -> HTTPException:
    """A value the database would not store, as a 422 a supervisor can read.

    The database's own words stay in the server log. They name column types
    and constraints, which help nobody holding a tablet and tell an attacker
    what the schema looks like.
    """
    db.rollback()
    logger.warning("a tablet's %s was refused by the database: %s", what,
                   getattr(e, "orig", e))
    return HTTPException(422, {"message": message, "problems": [
        f"one of the values in this {what} could not be stored: it is the wrong "
        f"kind of value, too long, or out of range. Nothing was saved."]})


@router.post("/sessions", status_code=201)
def device_submit(payload: dict, device: dict = Depends(_device),
                  db: Session = Depends(get_minehub_db)):
    """File one captured handover from a tablet.

    Idempotent on `client_uuid`, exactly as the person-facing endpoint is -- it
    is the same service -- so a retry after a dropped connection returns the
    original record rather than filing a second handover.

    ── CHECKED FIRST, AND THEN PASSED ON AS SENT ────────────────────────────
    The values are checked against what the columns hold before anything is
    looked up, and refused together, in words. The payload the service is
    given is still the one that arrived: see schemas/hoto_capture_input.py for
    why a parsed copy would break the retry of an older handover.
    """
    problems = inp.session_problems(payload)
    if problems:
        raise HTTPException(422, {"message": "The handover was not filed.",
                                  "problems": problems})

    # Never the employee number the tablet sent. The service attributes the
    # handover to the operator it names, as the register knows them, once it
    # has checked that operator belongs to this tablet's site; this is only
    # what is recorded when the capture names nobody, which the device's own
    # rules already refuse.
    actor = f"device:{device['device_code']}"
    payload = {**payload, "device_id": device["device_id"]}
    try:
        result = cap.submit(db, payload, actor, device=device)
    except cap.CaptureConflict as e:
        raise HTTPException(409, str(e))
    except cap.CaptureError as e:
        raise HTTPException(e.status, {"message": "The handover was not filed.",
                                       "problems": e.problems})
    except (DataError, IntegrityError) as e:
        if not _refused_value(e):
            raise
        raise _refused_by_database(db, e, "handover", "The handover was not filed.")
    dev.seen(db, device["device_id"])
    if not result["created"]:
        from fastapi.responses import JSONResponse
        from app.routers.hoto import _jsonable
        return JSONResponse(status_code=200, content=_jsonable(result))
    return result


@router.post("/photos", status_code=201)
def device_photo(photo_uuid: str | None = Form(default=None),
                 client_uuid: str | None = Form(default=None),
                 item_id: str | None = Form(default=None),
                 captured_at: str | None = Form(default=None),
                 sha256: str | None = Form(default=None),
                 lat: str | None = Form(default=None),
                 lon: str | None = Form(default=None),
                 accuracy_m: str | None = Form(default=None),
                 kind: str = Form(default='ITEM'),
                 file: UploadFile = File(...),
                 device: dict = Depends(_device),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """One photo from a tablet, uploaded on its own.

    ── THE FIELDS ARE TEXT, AND CHECKED HERE ────────────────────────────────
    They were typed as int and float, which FastAPI refused in its own shape
    -- a list the tablet shows as raw JSON -- and which let "nan" through as a
    position. Taken as text and checked in one place, a refusal reads like
    every other one this API gives.

    ── NOT async ────────────────────────────────────────────────────────────
    The photo is decoded and written again before it is stored
    (services/hoto_photos.py). That is real CPU work, and in an async handler
    it would run on the event loop every dashboard request also waits on. A
    plain handler runs in the worker's thread pool instead.
    """
    fields, problems = inp.photo_fields({
        "photo_uuid": photo_uuid, "client_uuid": client_uuid, "item_id": item_id,
        "captured_at": captured_at, "sha256": sha256,
        "lat": lat, "lon": lon, "accuracy_m": accuracy_m})
    if problems:
        raise HTTPException(422, {"message": "The photo was not stored.",
                                  "problems": problems})
    # One byte over the limit is enough to know it is over; there is no need
    # to hold the rest of an oversized upload in memory to say so.
    content = file.file.read(pho.MAX_BYTES + 1)
    if len(content) > pho.MAX_BYTES:
        raise HTTPException(422, {"message": "The photo was not stored.", "problems": [
            f"the photo is over the {pho.MAX_BYTES // 1024} kB limit"]})
    try:
        out = pho.receive(
            db, photo_uuid=fields.photo_uuid, client_uuid=fields.client_uuid,
            content=content, actor=f"device:{device['device_code']}",
            item_id=fields.item_id, captured_at=fields.captured_at,
            content_type=file.content_type or "image/jpeg", sha256=fields.sha256,
            lat=fields.lat, lon=fields.lon, accuracy_m=fields.accuracy_m, kind=kind,
            device_id=device["device_id"])
    except pho.PhotoError as e:
        raise HTTPException(e.status, {"message": "The photo was not stored.",
                                       "problems": e.problems})
    except (DataError, IntegrityError) as e:
        if not _refused_value(e):
            raise
        raise _refused_by_database(db, e, "photo", "The photo was not stored.")
    dev.seen(db, device["device_id"])
    return out


# ─────────────────────────────────────────────────────────────────────────────
# JOINING: the two endpoints a device calls BEFORE it has a credential
#
# These are the only unauthenticated handlers in the app, and they are narrow
# on purpose. Between them they can create one PENDING row and read back its
# status. They cannot read a machine, an operator, a defect or another device,
# and neither of them can produce a credential -- `register` because the
# database forbids a PENDING row from holding one (migration 110), and `claim`
# because it hands over only what an approver already decided to issue, to an
# installation that proves it is the one that asked.
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/register", status_code=202)
def device_register(payload: dict, request: Request,
                    db: Session = Depends(get_minehub_db)) -> dict:
    """A device asks to be allowed in.

    Returns 202 rather than 201 because nothing has been granted: the request
    has been recorded and a person now has to decide. Idempotent, so an app
    that asks again while waiting does not fill the approval queue with copies
    of itself.
    """
    # Unauthenticated, so the time limit matters here most of all.
    dev.limit_device_request(db)
    try:
        return dev.register(
            db,
            install_id=payload.get("install_id", ""),
            claim_secret=payload.get("claim_secret", ""),
            label=payload.get("label"),
            requested_by_name=payload.get("requested_by_name"),
            requested_by_emp=payload.get("requested_by_emp"),
            own_device=bool(payload.get("own_device")),
            requested_note=payload.get("requested_note"),
            platform=payload.get("platform"),
            os_version=payload.get("os_version"),
            manufacturer=payload.get("manufacturer"),
            model=payload.get("model"),
            app_version=payload.get("app_version"),
            build_number=payload.get("build_number"),
        )
    except dev.DeviceError as e:
        raise HTTPException(e.status, {"message": "This device could not be registered.",
                                       "problems": e.problems})


@router.post("/claim")
def device_claim(payload: dict, db: Session = Depends(get_minehub_db)) -> dict:
    """Have I been allowed yet? -- and if so, here is the credential, once.

    A POST rather than a GET because the claim secret must not travel in a URL,
    where it would be written into every access log between here and the
    device, and because collecting a credential changes the row.
    """
    dev.limit_device_request(db)
    try:
        return dev.claim(db, payload.get("install_id", ""),
                         payload.get("claim_secret", ""))
    except dev.DeviceError as e:
        raise HTTPException(e.status, {"message": "This device could not check its status.",
                                       "problems": e.problems})


@router.post("/locations")
def device_locations(payload: dict, device: dict = Depends(_device),
                     db: Session = Depends(get_minehub_db)) -> dict:
    """Where this device has been since it last managed to send.

    A batch, because a device in a pit is out of signal for most of a shift and
    then sends the whole morning at once. Idempotent per fix, so the retry that
    follows a dropped connection does not double the track.
    """
    try:
        out = dev.record_locations(db, device["device_id"],
                                   payload.get("fixes") or [])
    except dev.DeviceError as e:
        raise HTTPException(e.status, {"message": "The positions were not stored.",
                                       "problems": e.problems})
    dev.seen(db, device["device_id"])
    return out
