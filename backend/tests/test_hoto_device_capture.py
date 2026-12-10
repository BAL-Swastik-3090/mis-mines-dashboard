"""What a tablet may file: its own site, real names, sane values, real photos.

── WHY THIS FILE EXISTS ──────────────────────────────────────────────────────
A pre-VAPT review of the tablet API (docs/hoto-pre-vapt-review.md) found that
anything holding a device key could:

  6. file a handover for any machine at any site, under any employee number --
     the actor was read straight from the payload;
  7. send a value the server never checked, so a bad UUID, date, id or
     reading reached Postgres and came back as a 500, which the tablet then
     retried on every sync for ever;
  8. upload anything with an image/* header, EXIF and GPS included, stored
     as sent, attached to any tablet's handover, as many as it liked;
  9. sync the whole company's operator register from a tablet with no site;
  L5. replay another tablet's client_uuid and be handed that tablet's record.

Asserted THROUGH THE REAL ENDPOINTS, against the dev database, because most
of what was wrong was at the boundary: a 500 where a 422 belonged, a field
that was trusted, a lookup that did not ask whose it was. Only the device-key
check is stood in for, with a tablet of the test's own making; that check has
tests of its own.

Every handover here is dated February 2025, far from real records, and is
removed afterwards with its photos, as are the test tablets.

Run: python tests/test_hoto_device_capture.py
"""
import base64
import copy
import hashlib
import io
import json
import os
import sys
import uuid
from datetime import date

# This worktree's app must win over the production checkout that carries the
# virtualenv, or the test reports on a file nobody edited.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI                                   # noqa: E402
from fastapi.testclient import TestClient                     # noqa: E402
from PIL import Image                                         # noqa: E402
from sqlalchemy import text                                   # noqa: E402
from sqlalchemy.exc import IntegrityError                     # noqa: E402

from app.config import get_settings                           # noqa: E402
from app.minehub_db import get_minehub_db                     # noqa: E402
from app.routers import hoto_device as routes                 # noqa: E402
from app.services import hoto_capture as cap                  # noqa: E402
from app.services import hoto_masters as masters              # noqa: E402
from app.services import hoto_photos as pho                   # noqa: E402

if get_settings().pg_database != "devappdb":
    sys.exit(f"REFUSING: this writes handovers, and .env names "
             f"{get_settings().pg_database!r}, not devappdb")

ok = True


def check(name, got, want):
    global ok
    good = got == want
    ok = ok and good
    print(f"  {'PASS' if good else 'FAIL'}  {name}")
    if not good:
        print(f"        got {got!r}, wanted {want!r}")


db = next(get_minehub_db())
filed: list[int] = []
devices: list[int] = []

# ── the fixtures: one machine, its checklist, its site's people ─────────────

SITE = 1
asset = head = None
for a in db.execute(text("""
        SELECT asset_id, fleet_code, asset_type_id, plant_id FROM asset
         WHERE plant_id = :p AND status = 'ACTIVE' ORDER BY asset_id"""),
        {"p": SITE}).mappings():
    head = masters.resolve_template(db, a["asset_type_id"], plant_id=a["plant_id"])
    if head:
        asset = dict(a)
        break
if not asset:
    sys.exit("no machine at site 1 has a published checklist; nothing to test against")
items = cap._items_for(db, head["template_id"])

people = db.execute(text("""
    SELECT operator_id, operator_ref FROM operator
     WHERE plant_id = :p AND profile_status = 'ACTIVE' AND operator_ref IS NOT NULL
     ORDER BY operator_id LIMIT 3"""), {"p": SITE}).mappings().all()
A, B, C = (dict(p) for p in people)
retired = db.execute(text("""
    SELECT operator_id, operator_ref FROM operator
     WHERE plant_id = :p AND profile_status <> 'ACTIVE' AND operator_ref IS NOT NULL
     ORDER BY (profile_status = 'RETIRED') DESC, operator_id LIMIT 1"""),
    {"p": SITE}).mappings().first()
nobody = db.execute(text("SELECT max(operator_id) + 100000 FROM operator")).scalar()
other_site = db.execute(text("SELECT plant_id FROM plant WHERE plant_id <> :p ORDER BY 1 LIMIT 1"),
                        {"p": SITE}).scalar()


def clean(i):
    """Every check answered the way a sound machine reads, so nothing is raised."""
    rt = i["response_type"]
    if rt == "NUMERIC":
        lo, hi = i["min_value"], i["max_value"]
        mid = (float(lo) + float(hi)) / 2 if lo is not None and hi is not None else 1
        return {"item_id": i["item_id"], "answer": None, "numeric_value": mid,
                "remark": None, "photo_count": 0}
    if rt == "YES_NO":
        a = "NO" if (i["adverse_answer"] or "YES") == "YES" else "YES"
    elif rt == "LEVEL":
        a = "NORMAL"
    else:
        a = "OK"
    return {"item_id": i["item_id"], "answer": a, "numeric_value": None,
            "remark": None, "photo_count": 0}


ANSWERS = [clean(i) for i in items]
minute = 0


def handover(operator=None, **over):
    """A payload with EXACTLY the keys app 0.3.0 sends (session.ts payloadFor)."""
    global minute
    minute += 1
    op = operator or A
    p = {
        "client_uuid": str(uuid.uuid4()), "asset_id": asset["asset_id"],
        "shift_instance_id": None, "session_type": "MID_SHIFT", "sequence_no": 1,
        "operator_id": op["operator_id"], "operator_emp_id": op["operator_ref"],
        "template_id": head["template_id"], "template_version": head["version"],
        "meter_reading": 100, "meter_uom": None, "fuel_level": 55, "location_id": None,
        "status": "SUBMITTED", "blocked_reason": None,
        "captured_at": f"2025-02-11T{6 + minute // 60:02d}:{minute % 60:02d}:00.000Z",
        "production_day": date.today().isoformat(),
        "captured_offline": True, "bulk_answered": False,
        "captured_lat": 21.034675, "captured_lon": 85.758628, "gps_accuracy_m": 8.5,
        "gps_status": "OK", "master_cache_age_hours": 2, "remarks": None,
        "counterpart_operator_id": None, "counterpart_emp_id": None,
        "counterpart_absent": False,
        "recorded_by_operator_id": op["operator_id"],
        "recorded_by_emp_id": op["operator_ref"],
        "responses": copy.deepcopy(ANSWERS),
    }
    p.update(over)
    return p


def make_device(plant):
    d = db.execute(text("""
        INSERT INTO hoto_device (device_code, label, profile, plant_id)
        VALUES (:c, 'pre-VAPT test tablet', 'COMPANY', :p)
        RETURNING device_id, device_code, label, profile, plant_id
    """), {"c": f"TEST-VAPT-{uuid.uuid4().hex[:8]}", "p": plant}).mappings().first()
    db.commit()
    devices.append(d["device_id"])
    return dict(d)


# ── the real router, with the device-key check stood in for ─────────────────

app = FastAPI()
app.include_router(routes.router)
holding: dict = {}
app.dependency_overrides[routes._device] = lambda: dict(holding)
client = TestClient(app, raise_server_exceptions=False)


def as_tablet(d):
    holding.clear()
    holding.update(d)


def post(payload, raw=None):
    if raw is not None:
        return client.post("/api/hoto/device/sessions", content=raw,
                           headers={"Content-Type": "application/json"})
    r = client.post("/api/hoto/device/sessions", json=payload)
    if r.status_code in (200, 201) and r.json().get("session_id"):
        if r.json()["session_id"] not in filed:
            filed.append(r.json()["session_id"])
    return r


def problems(r):
    d = r.json().get("detail")
    return d.get("problems", []) if isinstance(d, dict) else [str(d)]


def mentions(r, *words):
    text_ = " ".join(problems(r)).lower()
    return all(w.lower() in text_ for w in words)


def jpeg(colour=(200, 30, 30), size=(64, 48), orientation=None, gps=True):
    """A JPEG as a phone writes one: EXIF with where it was taken and by what."""
    im = Image.new("RGB", size, colour)
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"
    exif[0x0110] = "PhoneModel X"
    if gps:
        exif[0x8825] = {1: "N", 2: (21.0, 2.0, 4.8), 3: "E", 4: (85.0, 45.0, 31.0)}
    if orientation:
        exif[0x0112] = orientation
    out = io.BytesIO()
    im.save(out, "JPEG", quality=70, exif=exif, comment=b"taken on shift B")
    return out.getvalue()


def upload(client_uuid, content, *, ctype="image/jpeg", sha=None, photo_uuid=None,
           **extra):
    fields = {"photo_uuid": photo_uuid or str(uuid.uuid4()), "client_uuid": client_uuid,
              "sha256": sha or hashlib.sha256(content).hexdigest(),
              "captured_at": "2025-02-11T06:30:00.000Z", "kind": "ITEM", **extra}
    return client.post("/api/hoto/device/photos", data=fields,
                       files={"file": ("evidence.jpg", content, ctype)}), fields["photo_uuid"]


def stored_photo(photo_uuid):
    return db.execute(text("""
        SELECT content, sha256, received_sha256, size_bytes, content_type
          FROM hoto_photo WHERE photo_uuid = CAST(:u AS uuid)"""),
        {"u": photo_uuid}).mappings().first()


try:
    site = make_device(SITE)
    elsewhere = make_device(other_site)
    no_site = make_device(None)
    print(f"machine {asset['fleet_code']}, checklist {head['template_id']} "
          f"v{head['version']} ({len(items)} checks); tablets at site {SITE}, "
          f"site {other_site}, and none")

    # ── 6: the site, and the names ──────────────────────────────────────────
    print("\n6. a tablet files for its own site, under real names")
    as_tablet(site)
    p = handover(B, confirmed_by="SOMEBODY-ELSE",
                 a_field_from_a_newer_app={"kept": "out of the way"})
    r = post(p)
    check("app 0.3.0's exact payload, plus a field it does not know, is filed",
          r.status_code, 201)
    check("and raises nothing", r.json().get("defects_raised"), [])
    row = db.execute(text("""
        SELECT confirmed_by, created_by, device_id FROM hoto_session
         WHERE session_id = :s"""), {"s": r.json()["session_id"]}).mappings().first()
    check("attributed to the operator as the register knows them, not to "
          "confirmed_by", (row["confirmed_by"], row["created_by"]),
          (B["operator_ref"], B["operator_ref"]))
    check("and recorded against the tablet", row["device_id"], site["device_id"])
    replayed = p

    r = post(handover(A, operator_emp_id=B["operator_ref"]))
    check("an employee number that is somebody else's is refused", r.status_code, 422)
    check("in words", mentions(r, "does not belong to"), True)

    r = post(handover(A, operator_id=None, operator_emp_id="CEO-0001",
                      recorded_by_operator_id=None, recorded_by_emp_id=None))
    check("an employee number nobody has is refused", r.status_code, 422)

    r = post(handover(A, operator_id=nobody, operator_emp_id=None))
    check("an operator id nobody has is refused", r.status_code, 422)
    check("as 'not one of this site's operators'",
          mentions(r, "not one of this site's operators"), True)

    r = post(handover(A, session_type="START_HANDOVER", counterpart_operator_id=nobody))
    check("the other side of the handover is checked too", r.status_code, 422)
    r = post(handover(A, recorded_by_operator_id=nobody, recorded_by_emp_id=None))
    check("and whoever held the tablet", r.status_code, 422)

    r = post(handover(A, session_type="START_HANDOVER", counterpart_operator_id=C["operator_id"],
                      counterpart_emp_id=C["operator_ref"]))
    check("a real takeover between two of the site's own is filed", r.status_code, 201)

    if retired:
        r = post(handover(dict(retired)))
        check("an operator who has since left is still accepted -- the capture "
              "may be days old", r.status_code, 201)
    else:
        print("  SKIP  no inactive operator at this site")

    if other_site is None:
        print("  SKIP  only one site exists")
    else:
        as_tablet(elsewhere)
        r = post(handover(A))
        check("a tablet at another site cannot file for this machine", r.status_code, 422)
        check("and is told the machine is not its site's",
              mentions(r, asset["fleet_code"], "not one of this site's machines"), True)
        check("nor name this site's operator",
              mentions(r, "the operator", "not one of this site's operators"), True)
        check("nor say this site's operator held the tablet",
              sum("not one of this site's operators" in x for x in problems(r)), 2)

    as_tablet(no_site)
    r = post(handover(A))
    check("a tablet with no site may still file a real operator's handover "
          "it captured before", r.status_code, 201)
    r = post(handover(A, operator_id=nobody, operator_emp_id=None))
    check("but not an operator who does not exist", r.status_code, 422)
    check("in words", mentions(r, "not on the operator register"), True)

    # ── L5: a replay is answered only to the tablet that filed it ───────────
    print("\nL5. a replay returns a record only to the tablet that filed it")
    as_tablet(site)
    r = post(replayed)
    check("the same tablet's retry gets its record back", r.status_code, 200)
    check("as a replay", r.json().get("created"), False)
    ref = r.json().get("session_ref")

    as_tablet(no_site)
    r = post(replayed)
    check("another tablet sending that client_uuid is refused", r.status_code, 409)
    check("and told nothing about the record",
          (bool(ref) and ref in r.text) or "session_id" in r.text, False)

    # ── 7: values are checked, and a refusal is a 422 in words ──────────────
    print("\n7. bad values are a 422 the tablet can show, never a 500")
    as_tablet(site)
    for name, over, word in [
        ("a client_uuid that is not a UUID", {"client_uuid": "not-a-uuid"}, "client_uuid"),
        ("a production day of 'yesterday'", {"production_day": "yesterday"}, "production_day"),
        ("a production day that does not exist", {"production_day": "2026-02-30"},
         "production_day"),
        ("a capture time that is not one", {"captured_at": "half past six"}, "captured_at"),
        ("an item id that is not a number",
         {"responses": [{**ANSWERS[0], "item_id": "abc"}] + ANSWERS[1:]}, "item_id"),
        ("an item id that is not whole",
         {"responses": [{**ANSWERS[0], "item_id": 5.5}] + ANSWERS[1:]}, "item_id"),
        ("a reading that is not a number",
         {"responses": [{**ANSWERS[0], "numeric_value": "full"}] + ANSWERS[1:]},
         "numeric_value"),
        ("a meter reading of 'full'", {"meter_reading": "full"}, "meter_reading"),
        ("a meter reading too big for its column", {"meter_reading": 1e12}, "meter_reading"),
        ("an id of true", {"asset_id": True}, "asset_id"),
        ("a latitude off the planet", {"captured_lat": 123.0}, "captured_lat"),
        ("remarks of 5,000 characters", {"remarks": "x" * 5000}, "remarks"),
        ("a check's remark of 3,000 characters",
         {"responses": [{**ANSWERS[0], "remark": "y" * 3000}] + ANSWERS[1:]}, "remark"),
        ("a reject reason of 3,000 characters", {"reject_reason": "z" * 3000},
         "reject_reason"),
        ("an employee number longer than its column", {"operator_emp_id": "E" * 40},
         "operator_emp_id"),
        ("answers that are not a list", {"responses": {"1": "OK"}}, "responses"),
    ]:
        r = post(handover(A, **over))
        check(f"{name}: 422", r.status_code, 422)
        check(f"{name}: names the field", mentions(r, word), True)

    raw = json.dumps(handover(A)).replace('"meter_reading": 100', '"meter_reading": NaN')
    r = post(None, raw=raw)
    check("NaN, which Python's JSON reader accepts, is refused", r.status_code, 422)

    print("\n7. what the database alone refuses is a 422 as well")
    r = post(handover(A, location_id=2**62))
    check("a location that does not exist (a foreign key): 422", r.status_code, 422)
    check("without the database's own words",
          ("location" in r.text.lower() or "foreign" in r.text.lower()), False)
    r = post(handover(A, session_type="START_HANDOVER", status="REJECTED",
                      counterpart_absent=True))
    check("a refused takeover with no reason (a CHECK): 422", r.status_code, 422)

    class _Orig(Exception):
        def __init__(self, state):
            self.sqlstate = state
    check("a unique violation is NOT turned into a 422 -- it is a retry racing "
          "itself, and must stay retryable",
          routes._refused_value(IntegrityError("x", {}, _Orig("23505"))), False)

    # ── 8: photos ───────────────────────────────────────────────────────────
    print("\n8. a photo is a picture, and only a picture")
    as_tablet(site)
    target = handover(A)
    r = post(target)
    check("a handover to attach photos to", r.status_code, 201)
    U = target["client_uuid"]

    original = jpeg()
    src = Image.open(io.BytesIO(original))
    check("the test photo really carries GPS", bool(src.getexif().get_ifd(0x8825)), True)
    r, first_uuid = upload(U, original)
    check("a phone's JPEG is stored", r.status_code, 201)
    got = stored_photo(first_uuid)
    kept = Image.open(io.BytesIO(bytes(got["content"])))
    check("with no EXIF at all", (len(kept.getexif()), b"Exif" in bytes(got["content"])),
          (0, False))
    check("so no GPS and no phone model", b"PhoneModel" in bytes(got["content"]), False)
    check("and no comment", b"shift B" in bytes(got["content"]), False)
    check("the same picture, the same size", kept.size, src.size)
    check("sha256 is of what is stored",
          got["sha256"], hashlib.sha256(bytes(got["content"])).hexdigest())
    check("received_sha256 is the tablet's", got["received_sha256"],
          hashlib.sha256(original).hexdigest())
    check("size_bytes is what is stored", got["size_bytes"], len(bytes(got["content"])))
    check("the response says the same", (r.json()["sha256"], r.json()["received_sha256"]),
          (got["sha256"], got["received_sha256"]))
    check("not bloated by the re-encode", got["size_bytes"] <= len(original), True)

    r, _ = upload(U, original)
    check("the same bytes under a new photo id are one photo, not two",
          (r.status_code, r.json().get("duplicate_of")), (201, first_uuid))
    r, _ = upload(U, original, photo_uuid=first_uuid)
    check("a retry of the same photo id is a replay", r.json().get("created"), False)

    turned = jpeg(colour=(30, 200, 30), size=(64, 48), orientation=6)
    r, turned_uuid = upload(U, turned)
    kept = Image.open(io.BytesIO(bytes(stored_photo(turned_uuid)["content"])))
    check("a photo taken sideways is stored upright, since its tag is dropped",
          (r.status_code, kept.size), (201, (48, 64)))

    png = io.BytesIO()
    Image.new("RGB", (20, 20), (0, 0, 255)).save(png, "PNG")
    r, png_uuid = upload(U, png.getvalue(), ctype="image/jpeg")
    check("a PNG labelled image/jpeg is stored as what it is",
          (r.status_code, stored_photo(png_uuid)["content_type"]), (201, "image/png"))

    # The same bytes mobile/src/core/sync/photos.contract.test.ts uploads.
    tiny = base64.b64decode(
        "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
        "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
        "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==")
    r, _ = upload(U, tiny)
    check("the mobile contract test's 1x1 JPEG still goes in", r.status_code, 201)

    r, _ = upload(U, original, sha="0" * 64)
    check("bytes that did not arrive intact: 409, so the tablet sends it again",
          r.status_code, 409)
    check("in the words the tablet matches", "did not arrive intact" in r.text, True)

    r, _ = upload(U, b"<html><script>alert(1)</script></html>")
    check("a page labelled image/jpeg is refused", r.status_code, 422)
    check("because it is not an image", mentions(r, "not a JPEG, PNG or WebP"), True)
    r, _ = upload(U, b"\xff\xd8\xff\xe0" + os.urandom(400))
    check("a file that only starts like a JPEG is refused", r.status_code, 422)
    check("because it cannot be read", mentions(r, "could not be read"), True)
    r, _ = upload(U, original[: len(original) // 2])
    check("half a JPEG, hashed as sent, is refused rather than stored", r.status_code, 422)

    big = io.BytesIO()
    Image.new("1", (6000, 5000)).save(big, "PNG")
    r, _ = upload(U, big.getvalue())
    check(f"a small file declaring 30 megapixels is refused unread ({len(big.getvalue())} "
          f"bytes)", (r.status_code, mentions(r, "megapixel")), (422, True))

    for name, extra, word in [
        ("an item id of 'abc'", {"item_id": "abc"}, "item_id"),
        ("a latitude of 'nan'", {"lat": "nan"}, "lat"),
        ("a clock reset to 1970", {"captured_at": "1970-01-01T00:00:00.000Z"}, "captured_at"),
        ("a malformed sha256", {"sha256": "abc"}, "sha256"),
    ]:
        r, _ = upload(U, jpeg(colour=(1, 2, 3)), **extra)
        check(f"{name}: 422 in words, not FastAPI's list",
              (r.status_code, mentions(r, word)), (422, True))

    held = db.execute(text("""SELECT count(*) FROM hoto_photo p JOIN hoto_session s
                               USING (session_id) WHERE s.client_uuid = CAST(:u AS uuid)"""),
                      {"u": U}).scalar()
    check(f"the cap is room for the longest checklist ({len(items)} checks) and an "
          f"operator photo", pho.MAX_PHOTOS_PER_SESSION >= 32, True)
    real_cap = pho.MAX_PHOTOS_PER_SESSION
    pho.MAX_PHOTOS_PER_SESSION = held       # so the test need not upload forty
    try:
        r, _ = upload(U, jpeg(colour=(9, 9, 9)))
        check("one photo more than a handover can carry is refused",
              (r.status_code, mentions(r, "the most one handover can carry")), (422, True))
        r, _ = upload(U, original)
        check("but a duplicate at the cap is still recognised, not refused",
              r.json().get("duplicate_of"), first_uuid)
    finally:
        pho.MAX_PHOTOS_PER_SESSION = real_cap

    print("\n8 / L5. and only on the tablet's own handover")
    as_tablet(no_site)
    r, _ = upload(U, jpeg(colour=(7, 7, 7)))
    check("another tablet cannot attach a photo to it", r.status_code, 409)
    check("and is told only what it would be told of a handover not yet filed",
          "no handover has been filed" in r.text, True)
    r, _ = upload(U, original, photo_uuid=first_uuid)
    check("nor replay its photo id to read the photo's details", r.status_code, 409)
    check("and learns nothing from trying", got["sha256"] in r.text, False)
    after = db.execute(text("""SELECT count(*) FROM hoto_photo p JOIN hoto_session s
                                USING (session_id) WHERE s.client_uuid = CAST(:u AS uuid)"""),
                       {"u": U}).scalar()
    check("nothing was stored by either attempt", after, held)

    # ── 9: what a tablet with no site is sent ───────────────────────────────
    print("\n9. a tablet with no site is sent nobody")
    as_tablet(no_site)
    r = client.get("/api/hoto/device/sync")
    check("the bundle is still sent", r.status_code, 200)
    check("with no operators", r.json()["operators"], [])
    check("and says why", r.json()["operator_scope"], "NO_SITE")
    check("and is not kept by anything in between", r.headers.get("cache-control"), "no-store")
    as_tablet(site)
    r = client.get("/api/hoto/device/sync")
    check("a tablet with a site gets its own people",
          (r.json()["operator_scope"], len(r.json()["operators"]) > 0), ("plant", True))
    check("and nobody else's",
          all(o["plant_id"] in (SITE, None) for o in r.json()["operators"]), True)
    check("also not kept", r.headers.get("cache-control"), "no-store")
finally:
    try:
        db.rollback()
        if filed:
            uuids = [str(u) for (u,) in db.execute(text(
                "SELECT client_uuid FROM hoto_session WHERE session_id = ANY(:s)"),
                {"s": filed})]
            db.execute(text("DELETE FROM ops_exception WHERE dedupe_key = ANY(:k)"),
                       {"k": [f"drift:{u}" for u in uuids]})
            db.execute(text("DELETE FROM hoto_session WHERE session_id = ANY(:s)"),
                       {"s": filed})
        if devices:
            # Anything a test tablet filed that this script lost track of goes
            # too, or the tablet cannot be deleted.
            db.execute(text("DELETE FROM hoto_session WHERE device_id = ANY(:d)"),
                       {"d": devices})
            db.execute(text("DELETE FROM hoto_device WHERE device_id = ANY(:d)"),
                       {"d": devices})
        db.commit()
        print(f"\n  ({len(filed)} test handovers, their photos and "
              f"{len(devices)} test tablets removed)")
    finally:
        db.close()

print("\n" + ("ALL PASS" if ok else "FAILURES ABOVE"))
sys.exit(0 if ok else 1)
