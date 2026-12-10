"""Receiving evidence from a tablet.

── THE UPLOAD IS IDEMPOTENT, BECAUSE IT WILL BE INTERRUPTED ─────────────────
A photo upload at a mine gate is a few hundred kilobytes over a signal that
lasts seconds. It will be cut off halfway, and the device will send it again.
So the device's own `photo_uuid` is the key: the same photo retried returns the
record that already exists rather than storing a second copy, exactly as
`client_uuid` does for the session itself.

── AND IT VERIFIES THE BYTES ────────────────────────────────────────────────
The device sends the sha256 it computed when it wrote the file. If the bytes
that arrive do not hash to it, the upload is refused rather than stored. A
truncated JPEG is not evidence, and the one thing worse than no photo is a
corrupt one that looks like a photo in the register until somebody opens it in
a dispute.

── THEN IT KEEPS THE PICTURE AND NOTHING ELSE ───────────────────────────────
What was stored used to be whatever arrived, trusted on its Content-Type
header alone. Two things were wrong with that. A photo's EXIF can carry where
it was taken and which phone took it, and a personal phone is enrolled as a
tablet too; that went into the register and out to anyone who downloaded the
photo. And a file that only CLAIMED to be a JPEG was stored and later served
as one -- a page, a script, or a JPEG with something else appended.

So the first bytes have to be a JPEG's, PNG's or WebP's, and the image is
decoded and written again with Pillow, keeping the pixels and dropping
everything else. A file Pillow cannot decode is refused; it was never a
photograph anybody could look at.

── WHICH HASH IS WHICH ──────────────────────────────────────────────────────
Re-encoding means the bytes stored are not the bytes the tablet hashed. So the
tablet's hash is checked against what ARRIVED, before anything is changed --
that is the integrity check, and it still sends a damaged upload back to be
retried. What is stored then gets its own hash:

    sha256           the stored content. A photo can always be checked
                     against it.
    received_sha256  what arrived, which the tablet's own record also holds
                     (migration 172). It ties the stored picture back to the
                     file on the tablet.

Pillow writes the same bytes for the same picture every time, so a photo sent
twice under two ids still lands on the same stored hash and is recognised as
one photo.
"""
from __future__ import annotations

import hashlib
import io
import logging
from typing import Any
from uuid import UUID

from PIL import Image, ImageOps
from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# The device downsizes to 1600px at 70% before upload, which lands at 200-400 kB.
# This is the ceiling on something having gone wrong, not a target.
MAX_BYTES = 6 * 1024 * 1024
ALLOWED_TYPES = ("image/jpeg", "image/png", "image/webp")

#: Width x height, read from the header before anything is decoded. The app
#: sends about 2 megapixels (1600px on the long edge). This is above anything
#: a 6 MB phone photo holds, and stops a small file that declares a huge
#: picture from making the server allocate gigabytes to decode it.
MAX_PIXELS = 25_000_000

#: How many photos one handover can carry. The longest checklist has 31
#: checks, so this is one photo for each of them, the operator's own photo, and
#: a few retakes. The point is to stop a session being filled with thousands
#: of uploads, not to ration evidence: a refused photo is shown to a
#: supervisor on the tablet, not lost.
MAX_PHOTOS_PER_SESSION = 40

#: The first bytes of each format accepted, the type it is stored and served
#: as, and the name Pillow knows it by. A JPEG starts FF D8 FF; a PNG with its
#: eight-byte signature; a WebP is a RIFF container with WEBP at byte 8.
_FORMATS = (
    (lambda b: b[:3] == b"\xff\xd8\xff", "image/jpeg", "JPEG"),
    (lambda b: b[:8] == b"\x89PNG\r\n\x1a\n", "image/png", "PNG"),
    (lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP", "image/webp", "WEBP"),
)

#: The only metadata kept. An ICC profile is colour, and dropping it would
#: shift the colours of a photo from a wide-gamut phone; PNG transparency is
#: part of the picture. Everything else -- EXIF, XMP, comments, text chunks --
#: is what this exists to remove.
_KEEP_INFO = ("icc_profile", "transparency")


class PhotoError(ValueError):
    def __init__(self, problems: list[str], status: int = 422):
        self.problems = problems
        self.status = status
        super().__init__("; ".join(problems))


def _existing(db: Session, photo_uuid: str) -> dict[str, Any] | None:
    row = db.execute(text("""
        SELECT p.photo_id, p.photo_uuid, p.session_id, p.item_id, p.sha256,
               p.size_bytes, p.received_at, s.session_ref,
               -- Whose it is. Not returned; see the replay in receive().
               s.device_id
          FROM hoto_photo p
          JOIN hoto_session s ON s.session_id = p.session_id
         WHERE p.photo_uuid = CAST(:u AS uuid)
    """), {"u": photo_uuid}).mappings().first()
    return dict(row) if row else None


def _image_type(content: bytes) -> tuple[str, str] | None:
    """(content type, Pillow format) from the first bytes, or None."""
    for matches, content_type, fmt in _FORMATS:
        if matches(content):
            return content_type, fmt
    return None


def _picture_only(content: bytes, fmt: str) -> bytes:
    """The same picture, written again with no metadata but colour.

    A JPEG that needs no turning is written with quality="keep", which reuses
    its own quantisation tables and subsampling: no second round of
    compression loss, and about the size it arrived at. That is every photo
    the app takes, because the app's resizer writes no orientation tag.

    One that DOES carry an orientation tag is turned upright first, because
    the tag is about to be dropped and the photo would otherwise be stored on
    its side -- and turning it means re-compressing, so at quality 90.

    Raises PhotoError when the picture is too large to decode or cannot be
    decoded at all.
    """
    try:
        with Image.open(io.BytesIO(content), formats=[fmt]) as im:
            width, height = im.size
            if width * height > MAX_PIXELS:
                raise PhotoError([f"the photo is {width}x{height} pixels, over the "
                                  f"{MAX_PIXELS // 1_000_000} megapixel limit"])
            kept = {k: im.info[k] for k in _KEEP_INFO if k in im.info}
            upright_already = im.getexif().get(0x0112, 1) in (None, 1)
            out = io.BytesIO()
            if fmt == "JPEG" and upright_already:
                # Cleared on the image itself: Pillow carries a JPEG's comment
                # over from `info` when it saves, whatever is passed in.
                im.info = kept
                im.save(out, "JPEG", quality="keep",
                        icc_profile=kept.get("icc_profile"))
            else:
                picture = ImageOps.exif_transpose(im)
                picture.info = kept
                if fmt == "JPEG":
                    picture.save(out, "JPEG", quality=90,
                                 icc_profile=kept.get("icc_profile"))
                elif fmt == "PNG":
                    picture.save(out, "PNG", icc_profile=kept.get("icc_profile"))
                else:
                    picture.save(out, "WEBP", quality=90,
                                 icc_profile=kept.get("icc_profile") or "")
            return out.getvalue()
    except PhotoError:
        raise
    except Exception:                                        # noqa: BLE001
        # Pillow says "cannot decode" in several ways -- OSError, SyntaxError,
        # ValueError, a decompression-bomb error -- and every one of them
        # means the same thing here: nobody could ever have looked at it.
        logger.info("a photo could not be decoded as %s", fmt, exc_info=True)
        raise PhotoError([f"the file could not be read as a {fmt} image"])


def receive(db: Session, *, photo_uuid: str, client_uuid: str, content: bytes,
            actor: str, item_id: int | None = None,
            captured_at: str | None = None, content_type: str = "image/jpeg",
            sha256: str | None = None, lat: float | None = None,
            lon: float | None = None, accuracy_m: float | None = None,
            kind: str = 'ITEM', device_id: int | None = None) -> dict[str, Any]:
    """Store one photo against a handover the device has already filed.

    `client_uuid` is the SESSION's id, not the photo's. The device does not know
    the server's session_id -- it never has one until the session has synced --
    so a photo is addressed by the same key the session was filed under.

    `device_id` is the tablet uploading, when it is one. A tablet may attach
    photos only to its own handovers and replay only its own photos. The
    dashboard passes none: a person there is already allowed to see every
    handover.
    """
    kind = (kind or 'ITEM').upper()
    if kind not in ('ITEM', 'OPERATOR'):
        kind = 'ITEM'
    if kind == 'OPERATOR':
        # A photograph of a person is not evidence against a check, and the
        # database will not let it pretend to be.
        item_id = None

    problems: list[str] = []
    if not photo_uuid:
        problems.append("photo_uuid is required — it is what makes a retry safe")
    if not client_uuid:
        problems.append("client_uuid (the handover's) is required")
    if not content:
        problems.append("the photo is empty")
    if content and len(content) > MAX_BYTES:
        problems.append(f"the photo is {len(content) // 1024} kB, over the "
                        f"{MAX_BYTES // 1024} kB limit")
    if content_type not in ALLOWED_TYPES:
        problems.append(f"{content_type} is not an image type this accepts")
    for name, value in (("photo_uuid", photo_uuid), ("client_uuid", client_uuid)):
        if value:
            try:
                UUID(value)
            except ValueError:
                problems.append(f"{name} is not a UUID")
    if problems:
        raise PhotoError(problems)

    # ── already here? ───────────────────────────────────────────────────────
    prior = _existing(db, photo_uuid)
    if prior:
        owner = prior.pop("device_id")
        if device_id is not None and owner != device_id:
            # ANOTHER TABLET'S PHOTO. Its id was being answered with that
            # photo's session, hash and size to anyone who sent it. Refused
            # without a word about it; a tablet never reuses an id it did
            # not generate, so this is not a retry.
            raise PhotoError(["this photo_uuid already belongs to a photo this "
                              "tablet did not send"], status=409)
        # A retry of the same photo. Returning the original is the correct
        # answer; the device clears it from its queue and moves on.
        return {"created": False, **prior}

    digest = hashlib.sha256(content).hexdigest()
    if sha256 and sha256.lower() != digest:
        # THE BYTES DID NOT SURVIVE THE JOURNEY. Refused, so the device keeps
        # it queued and sends it again, rather than the register holding
        # something that is not the photograph anybody took.
        raise PhotoError(
            ["the photo did not arrive intact — the device computed "
             f"{sha256.lower()[:12]}… and {digest[:12]}… arrived. "
             "Keep it queued and send it again."], status=409)

    # ── is it a picture at all? ─────────────────────────────────────────────
    # The header is what the sender says; the first bytes are what it is.
    sniffed = _image_type(content)
    if sniffed is None:
        raise PhotoError(["the file is not a JPEG, PNG or WebP image"])
    content_type, fmt = sniffed

    # ── whose handover? ─────────────────────────────────────────────────────
    # A tablet's lookup is limited to its own handovers, so another tablet's
    # looks exactly like one not filed yet and nothing is learned from asking.
    session = db.execute(text("""
        SELECT session_id, session_ref FROM hoto_session
         WHERE client_uuid = CAST(:u AS uuid)
           AND (CAST(:d AS bigint) IS NULL OR device_id = CAST(:d AS bigint))
    """), {"u": client_uuid, "d": device_id}).mappings().first()
    if not session:
        # The session has not synced yet. NOT an error the device should treat
        # as fatal: the ordering is the device's to fix, and it will send the
        # session first and retry this.
        raise PhotoError(
            [f"no handover has been filed under {client_uuid} yet — "
             "send the handover first, then the photo"], status=409)

    # Decoded only once the upload is known to be intact and to belong
    # somewhere, because it is the expensive step.
    stored = _picture_only(content, fmt)
    stored_hash = hashlib.sha256(stored).hexdigest()

    # ── one photo, or one more than a handover can carry? ───────────────────
    # The session row is locked so that twenty uploads at once cannot each
    # count thirty-nine and all go in.
    db.execute(text("SELECT 1 FROM hoto_session WHERE session_id = :s FOR UPDATE"),
               {"s": session["session_id"]})
    same = db.execute(text("""
        SELECT photo_id, photo_uuid, received_at, sha256, size_bytes FROM hoto_photo
         WHERE session_id = :s AND COALESCE(item_id, -1) = COALESCE(:i, -1)
           -- the stored picture; what arrived, from this release on; and what
           -- arrived, from before it, when that is what was stored
           AND (sha256 = :stored OR received_sha256 = :received OR sha256 = :received)
         ORDER BY photo_id LIMIT 1
    """), {"s": session["session_id"], "i": item_id, "stored": stored_hash,
           "received": digest}).mappings().first()
    if same:
        # These exact bytes are already attached to this check under a
        # different uuid -- a device whose local row was lost and recreated.
        # One photo, not two, and the device should stop sending it.
        db.commit()
        logger.info("photo %s is a duplicate of %s", photo_uuid, same["photo_uuid"])
        return {"created": False, "duplicate_of": str(same["photo_uuid"]),
                "session_id": session["session_id"],
                "session_ref": session["session_ref"],
                "photo_id": same["photo_id"],
                "sha256": same["sha256"], "size_bytes": same["size_bytes"]}

    held = db.execute(text("SELECT count(*) FROM hoto_photo WHERE session_id = :s"),
                      {"s": session["session_id"]}).scalar()
    if held >= MAX_PHOTOS_PER_SESSION:
        db.rollback()
        raise PhotoError(
            [f"{session['session_ref']} already has {held} photos, the most one "
             f"handover can carry. This one was not stored."])

    label = None
    response_id = None
    if item_id is not None:
        r = db.execute(text("""
            SELECT response_id, item_label FROM hoto_response
             WHERE session_id = :s AND item_id = :i
        """), {"s": session["session_id"], "i": item_id}).mappings().first()
        if r:
            response_id = r["response_id"]
            label = r["item_label"]

    row = db.execute(text("""
        INSERT INTO hoto_photo
            (photo_uuid, session_id, response_id, item_id, item_label,
             sha256, size_bytes, content_type, content, captured_at,
             captured_lat, captured_lon, gps_accuracy_m, uploaded_by, kind,
             received_sha256)
        VALUES (CAST(:pu AS uuid), :s, :r, :i, :lbl, :h, :n, :ct, :blob,
                COALESCE(CAST(:cap AS timestamptz), now()),
                :lat, :lon, :acc, :by, :kind, :rh)
        ON CONFLICT (session_id, COALESCE(item_id, -1), sha256) DO NOTHING
        RETURNING photo_id, photo_uuid, received_at
    """), {"pu": photo_uuid, "s": session["session_id"], "r": response_id,
           "i": item_id, "lbl": label, "h": stored_hash, "n": len(stored),
           "ct": content_type, "blob": stored, "cap": captured_at,
           "lat": lat, "lon": lon, "acc": accuracy_m, "by": actor,
           "kind": kind, "rh": digest}).mappings().first()

    if row is None:
        # The duplicate check above runs under the session's lock, so this is
        # only reachable if that lock was somehow not held. Kept rather than
        # trusted away: the answer is still "one photo, not two".
        same = db.execute(text("""
            SELECT photo_id, photo_uuid, received_at, sha256, size_bytes FROM hoto_photo
             WHERE session_id = :s AND COALESCE(item_id, -1) = COALESCE(:i, -1)
               AND sha256 = :h
        """), {"s": session["session_id"], "i": item_id, "h": stored_hash}).mappings().first()
        db.commit()
        logger.info("photo %s is a duplicate of %s", photo_uuid,
                    same["photo_uuid"] if same else "?")
        return {"created": False, "duplicate_of": str(same["photo_uuid"]) if same else None,
                "session_id": session["session_id"],
                "session_ref": session["session_ref"],
                "photo_id": same["photo_id"] if same else None,
                "sha256": same["sha256"] if same else stored_hash,
                "size_bytes": same["size_bytes"] if same else len(stored)}

    db.commit()
    logger.info("photo %s (%d kB as sent, %d kB stored) stored against %s",
                photo_uuid, len(content) // 1024, len(stored) // 1024,
                session["session_ref"])
    return {"created": True,
            "photo_id": row["photo_id"],
            "photo_uuid": str(row["photo_uuid"]),
            "session_id": session["session_id"],
            "session_ref": session["session_ref"],
            "response_id": response_id,
            # What is STORED, as the register and a replay both report it.
            "sha256": stored_hash,
            "size_bytes": len(stored),
            # What arrived, which is what the tablet hashed.
            "received_sha256": digest,
            "received_at": row["received_at"].isoformat()}


def listing(db: Session, session_id: int) -> list[dict[str, Any]]:
    """What has arrived for this handover. Metadata only — never the bytes."""
    rows = db.execute(text("""
        SELECT ph.photo_id, ph.photo_uuid, ph.item_id, ph.item_label,
               ph.sha256, ph.size_bytes, ph.content_type,
               ph.captured_at, ph.received_at, ph.uploaded_by,
               -- ITEM evidence or the OPERATOR's own photo: a screen has to
               -- tell them apart, and a defect's photo list must never show a
               -- photograph of a person as evidence of a fault.
               ph.kind,
               -- Where it was taken. For a picture of a machine in a pit this
               -- is most of what makes it evidence.
               ph.captured_lat, ph.captured_lon, ph.gps_accuracy_m,

               -- WHICH TABLET TOOK IT. A photograph is evidence, and evidence
               -- is worth what its provenance is worth: "a photo" and "a photo
               -- from the tablet issued to the Kaliapani night shift, running
               -- app 0.1.0" are different things to anybody checking a claim
               -- months later. All of it is already recorded at enrolment;
               -- until now none of it reached the screen.
               d.device_code, d.label AS device_label, d.profile AS device_profile,
               d.manufacturer AS device_manufacturer, d.model AS device_model,
               d.platform AS device_platform, d.os_version AS device_os_version,
               d.app_version AS device_app_version,

               -- AND WHO WAS ON THE MACHINE. Carried on the handover rather
               -- than on the photograph, which is the point: it says whose
               -- shift this evidence belongs to.
               s.operator_emp_id,
               COALESCE(pa.display_name, pa.legal_name) AS operator_name
          FROM hoto_photo ph
          JOIN hoto_session s   ON s.session_id = ph.session_id
          LEFT JOIN hoto_device d ON d.device_id = s.device_id
          LEFT JOIN operator o    ON o.operator_id = s.operator_id
          LEFT JOIN party pa      ON pa.party_id = o.party_id
         WHERE ph.session_id = :s
         ORDER BY ph.captured_at, ph.photo_id
    """), {"s": session_id}).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["photo_uuid"] = str(d["photo_uuid"])
        for k in ("captured_lat", "captured_lon", "gps_accuracy_m"):
            if d.get(k) is not None:
                d[k] = float(d[k])
        out.append(d)
    return out


def content_of(db: Session, photo_id: int) -> tuple[bytes, str] | None:
    row = db.execute(text("""
        SELECT content, content_type FROM hoto_photo WHERE photo_id = :p
    """), {"p": photo_id}).mappings().first()
    if not row:
        return None
    return bytes(row["content"]), row["content_type"]


def evidence_gaps(db: Session, days: int = 7) -> list[dict[str, Any]]:
    """Checks whose photos were attested to but have not arrived.

    The question this answers is "is anything still stuck on a tablet", and it
    is the one report that makes an offline system honest: a photo that never
    arrives is indistinguishable from one never taken unless somebody looks.
    """
    rows = db.execute(text("""
        SELECT e.response_id, e.session_id, s.session_ref, a.fleet_code,
               e.item_label, e.photos_attested, e.photos_arrived,
               s.captured_at, s.operator_emp_id,
               EXTRACT(DAY FROM now() - s.captured_at)::int AS age_days
          FROM hoto_response_evidence e
          JOIN hoto_session s ON s.session_id = e.session_id
          JOIN asset a ON a.asset_id = s.asset_id
         WHERE e.evidence_state = 'PENDING'
           AND s.captured_at >= now() - make_interval(days => :d)
         ORDER BY s.captured_at DESC
    """), {"d": days}).mappings().all()
    return [dict(r) for r in rows]
