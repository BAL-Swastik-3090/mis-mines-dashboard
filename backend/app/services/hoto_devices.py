"""Enrolling a tablet, and letting it in afterwards.

── WHY A TABLET DOES NOT SIGN IN AS A PERSON ────────────────────────────────
It was going to. The app read a dashboard session cookie out of secure storage,
and that would have failed on the first morning of the trial for three separate
reasons, none of which are obvious until you try it:

  * the session JWT expires after twenty minutes of idle, and a tablet in a cab
    is idle for most of a shift;
  * the platform permits ONE session per employee, so two tablets enrolled
    against the same person evict each other, silently, mid-shift;
  * it would mean typing a dashboard password into a shared tablet in a pit,
    which is the opposite of what `hoto_device.profile = 'COMPANY'` exists to
    describe.

So a tablet carries a DEVICE credential: long-lived, revocable, naming a device
rather than a person, and granting exactly the three things a device does --
pull masters, file handovers, upload photos. It can read nothing else.

── IDENTITY IS STILL PER CAPTURE ────────────────────────────────────────────
The device token says which tablet. It says nothing about who is holding it,
and must not: the operator is identified inside each payload, once, for that
handover only. A device credential that doubled as a login would reintroduce
exactly the inherited-identity problem the whole capture flow is built to
avoid.

── THE TOKEN IS SHOWN ONCE ──────────────────────────────────────────────────
Only its hash is stored, as `hoto_device.token_hash` (migration 106) was always
shaped for. A lost token is not recoverable; the device is re-enrolled, which
is one command and leaves a trail. Recoverable secrets are how a credential
ends up in a WhatsApp group.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

TOKEN_BYTES = 32


class DeviceError(ValueError):
    def __init__(self, problems: list[str], status: int = 422):
        self.problems = problems
        self.status = status
        super().__init__("; ".join(problems))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ── enrolment (a person with hoto.admin does this) ───────────────────────────

def enrol(db: Session, *, device_code: str, label: str, profile: str,
          actor: str, plant_id: int | None = None,
          location_id: int | None = None, remarks: str | None = None) -> dict[str, Any]:
    """Register a tablet and issue its credential.

    Returns the token in the clear EXACTLY ONCE. Nothing stores it, including
    this function's caller, beyond the one response.
    """
    problems: list[str] = []
    code = (device_code or "").strip().upper()
    if not code:
        problems.append("a device code is required — something written on the tablet")
    if len(code) > 32:
        problems.append("the device code is longer than 32 characters")
    if not (label or "").strip():
        problems.append("a label is required — where this tablet lives")
    if profile not in ("PERSONAL", "COMPANY"):
        problems.append("profile must be COMPANY (a shared tablet) or PERSONAL (one person's phone)")
    if problems:
        raise DeviceError(problems)

    existing = db.execute(text("""
        SELECT device_id, status FROM hoto_device WHERE device_code = :c
    """), {"c": code}).mappings().first()
    if existing:
        raise DeviceError(
            [f"{code} is already enrolled. Re-issue its token or revoke it first."],
            status=409)

    token = secrets.token_urlsafe(TOKEN_BYTES)
    row = db.execute(text("""
        INSERT INTO hoto_device
            (device_code, label, profile, plant_id, location_id,
             token_hash, token_issued_at, status, enrolled_by, remarks)
        VALUES (:c, :l, :p, :pl, :loc, :h, now(), 'ACTIVE', :by, :rem)
        RETURNING device_id, device_code, label, profile, enrolled_at
    """), {"c": code, "l": label.strip(), "p": profile, "pl": plant_id,
           "loc": location_id, "h": _hash(token), "by": actor,
           "rem": remarks}).mappings().first()
    db.commit()
    logger.info("device %s enrolled by %s", code, actor)

    return {**dict(row),
            "enrolled_at": row["enrolled_at"].isoformat(),
            # Shown once. Say so in the payload itself, so a UI that forgets to
            # say it is still handing over something that says it.
            "token": token,
            "token_note": ("Write this into the tablet now. It is not stored and "
                           "cannot be shown again — a lost token means re-enrolling "
                           "the device, which is one command.")}


def reissue(db: Session, device_code: str, actor: str) -> dict[str, Any]:
    """A new token for a tablet that lost its one. The old token stops working."""
    code = device_code.strip().upper()
    dev = db.execute(text("""
        SELECT device_id, status FROM hoto_device WHERE device_code = :c
    """), {"c": code}).mappings().first()
    if not dev:
        raise DeviceError([f"no device enrolled as {code}"], status=404)
    if dev["status"] == "REVOKED":
        raise DeviceError(
            [f"{code} is revoked. Enrol it again rather than re-issuing to it."], status=409)

    token = secrets.token_urlsafe(TOKEN_BYTES)
    # An approval still waiting to be collected is cancelled too: authenticate()
    # refuses any row that holds one, so leaving it would refuse this new token.
    db.execute(text("""
        UPDATE hoto_device SET token_hash = :h, token_issued_at = now(),
               pending_token = NULL, pending_token_expires_at = NULL,
               status = 'ACTIVE', remarks = COALESCE(remarks, '') ||
               ' | token re-issued by ' || :by || ' on ' || to_char(now(), 'DD Mon YYYY')
         WHERE device_id = :d
    """), {"h": _hash(token), "d": dev["device_id"], "by": actor})
    db.commit()
    logger.info("device %s token re-issued by %s", code, actor)
    return {"device_code": code, "token": token,
            "token_note": "The tablet's previous token stopped working the moment this was issued."}


# ── blocking a tablet, and letting it back ───────────────────────────────────
#
# Asked for on 16 Nov: "from the dashboard can I block any device". Revoking
# could already stop one, but for good: its credential is erased, it has to
# register and be approved again, and whatever it holds can never be sent. That
# is right for a tablet that is gone; it is wrong for one left in a canteen
# and found the next morning.
#
# A BLOCK keeps the credential and only refuses it (status SUSPENDED, which
# migrations 106 and 110 already allow). The tablet is told why, keeps every
# handover it holds, and sends them the moment it is unblocked. No schema
# change: who did it and when goes on the device's remarks, the way re-issuing
# a token already does, and the reason sits in decided_reason, which is what
# the tablet is shown.

def block(db: Session, device_code: str, actor: str, reason: str) -> dict[str, Any]:
    """Refuse an active tablet until it is unblocked. Nothing on it is lost."""
    code = (device_code or "").strip().upper()
    why = _clean(reason, 500)
    if not why:
        raise DeviceError(["say why the tablet is being blocked — whoever is "
                           "holding it is shown the reason"])
    n = db.execute(text("""
        UPDATE hoto_device
           SET status = 'SUSPENDED', decided_reason = :r,
               remarks = COALESCE(remarks || ' | ', '') || 'blocked by ' || :by || ' on '
                         || to_char(now(), 'DD Mon YYYY HH24:MI') || ': ' || :r
         WHERE device_code = :c AND status = 'ACTIVE'
    """), {"c": code, "r": why, "by": actor}).rowcount
    if not n:
        raise DeviceError([f"no active tablet is enrolled as {code}"], status=404)
    db.commit()
    logger.warning("device %s blocked by %s: %s", code, actor, why)
    return {"device_code": code, "status": "SUSPENDED",
            "note": ("Blocked. The tablet is refused from its next call, keeps "
                     "everything it holds, and sends it once unblocked.")}


def unblock(db: Session, device_code: str, actor: str, reason: str | None = None) -> dict[str, Any]:
    """Let a blocked tablet back in, with the same credential it had."""
    code = (device_code or "").strip().upper()
    why = _clean(reason, 500)
    n = db.execute(text("""
        UPDATE hoto_device
           SET status = 'ACTIVE', decided_reason = :r,
               remarks = COALESCE(remarks || ' | ', '') || 'unblocked by ' || :by || ' on '
                         || to_char(now(), 'DD Mon YYYY HH24:MI')
                         || COALESCE(': ' || :r, '')
         WHERE device_code = :c AND status = 'SUSPENDED'
    """), {"c": code, "r": why, "by": actor}).rowcount
    if not n:
        raise DeviceError([f"no blocked tablet is enrolled as {code}"], status=404)
    db.commit()
    logger.info("device %s unblocked by %s", code, actor)
    return {"device_code": code, "status": "ACTIVE",
            "note": "Unblocked. Anything waiting on the tablet goes at its next send."}


def revoke(db: Session, device_code: str, actor: str, reason: str) -> dict[str, Any]:
    """Stop a tablet. Its queued handovers are not deleted — see below."""
    code = device_code.strip().upper()
    if not (reason or "").strip():
        raise DeviceError(["say why the device is being revoked"])

    n = db.execute(text("""
        UPDATE hoto_device
           SET status = 'REVOKED', revoked_by = :by, revoked_at = now(),
               token_hash = NULL,
               -- An approval nobody collected is a credential in the clear;
               -- a revoked row has no reason to keep one.
               pending_token = NULL, pending_token_expires_at = NULL,
               remarks = COALESCE(remarks || ' | ', '') || :r
         WHERE device_code = :c AND status <> 'REVOKED'
    """), {"c": code, "by": actor, "r": reason.strip()}).rowcount
    if not n:
        raise DeviceError([f"no active device enrolled as {code}"], status=404)
    db.commit()
    logger.warning("device %s revoked by %s: %s", code, actor, reason)

    # SAID OUT LOUD, because it is the consequence somebody will not think of.
    # Anything that tablet captured and has not sent is now unsendable, and
    # nothing on the server can retrieve it.
    return {"device_code": code, "status": "REVOKED",
            "warning": ("Anything this tablet captured and has not yet sent can no "
                        "longer be sent. Sync it before revoking if that matters.")}


def listing(db: Session) -> list[dict[str, Any]]:
    # The approver is about to read the queue, so it should be the real one:
    # nothing in it older than a week, and no approval shown as still
    # collectable after its pickup window closed.
    expire_stale(db)
    rows = db.execute(text("""
        SELECT d.device_id, d.device_code, d.label, d.profile, d.status,
               d.plant_id, p.name AS plant_name, d.location_id, l.name AS location_name,
               d.token_issued_at, d.last_seen_at, d.last_sync_at, d.app_version,
               d.enrolled_by, d.enrolled_at, d.revoked_by, d.revoked_at, d.remarks,
               d.platform, d.os_version, d.manufacturer, d.model, d.build_number,
               d.requested_at, d.requested_by_name, d.requested_note,
               d.approved_by, d.approved_at, d.decided_reason,
               d.last_location_at, d.last_lat, d.last_lon, d.last_accuracy_m,
               d.last_battery_pct, d.last_is_charging,
               d.track_location, d.location_interval_s,
               (d.pending_token IS NOT NULL
                AND d.pending_token_expires_at > now()) AS awaiting_pickup,
               (SELECT count(*) FROM hoto_device_location gl
                 WHERE gl.device_id = d.device_id) AS location_pings,
               (SELECT count(*) FROM hoto_session s WHERE s.device_id = d.device_id) AS sessions_filed,
               -- WHO USES IT, from the handovers it sent: whoever filled the
               -- last one in (the operator, when nobody else is named), and how
               -- many different people have filled one in on it in 30 days.
               (SELECT COALESCE(rp.display_name, rp.legal_name, op.display_name, op.legal_name)
                  FROM hoto_session s
                  LEFT JOIN operator ro ON ro.operator_id = s.recorded_by_operator_id
                  LEFT JOIN party rp ON rp.party_id = ro.party_id
                  LEFT JOIN operator oo ON oo.operator_id = s.operator_id
                  LEFT JOIN party op ON op.party_id = oo.party_id
                 WHERE s.device_id = d.device_id
                 ORDER BY s.received_at DESC LIMIT 1) AS last_used_by,
               (SELECT COALESCE(s.recorded_by_emp_id, s.operator_emp_id)
                  FROM hoto_session s WHERE s.device_id = d.device_id
                 ORDER BY s.received_at DESC LIMIT 1) AS last_used_by_emp,
               (SELECT count(DISTINCT COALESCE(s.recorded_by_operator_id, s.operator_id))
                  FROM hoto_session s
                 WHERE s.device_id = d.device_id
                   AND s.received_at > now() - interval '30 days') AS people_30d,
               (SELECT max(s.received_at) FROM hoto_session s WHERE s.device_id = d.device_id) AS last_handover_at
          FROM hoto_device d
          LEFT JOIN plant p ON p.plant_id = d.plant_id
          LEFT JOIN location l ON l.location_id = d.location_id
         ORDER BY (d.status = 'PENDING') DESC, d.requested_at DESC NULLS LAST,
                  d.status, d.device_code
    """)).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["registered_to_name"], d["registered_to_emp"] = _split_registered_to(d.get("requested_by_name"))
        out.append(d)
    return out


def set_owner(db: Session, device_code: str, actor: str, *, name: str | None,
              emp: str | None, profile: str | None = None,
              label: str | None = None) -> dict[str, Any]:
    """Say whose a device is: the person it is registered to, whether it is
    their own phone or a company tablet, and what to call it. For devices that
    registered before the app asked, and for a tablet that changes hands."""
    code = (device_code or "").strip().upper()
    problems: list[str] = []
    if not _clean(name, 80):
        problems.append("say whose device this is")
    e = _clean(emp, 20)
    if e and not _EMP_RE.match(e):
        problems.append("an employee number is letters, digits, / or - only")
    pr = (profile or "").upper() or None
    if pr and pr not in ("PERSONAL", "COMPANY"):
        problems.append("a device is someone's own phone (PERSONAL) or a company tablet (COMPANY)")
    if problems:
        raise DeviceError(problems)
    owner = _registered_to(name, e)
    n = db.execute(text("""
        UPDATE hoto_device
           SET requested_by_name = :o,
               profile = COALESCE(:pr, profile),
               label = COALESCE(:l, label),
               remarks = COALESCE(remarks || ' | ', '') || 'registered to ' || CAST(:o_note AS text)
                         || ' by ' || :by || ' on ' || to_char(now(), 'DD Mon YYYY HH24:MI')
         WHERE device_code = :c
    """), {"o": owner, "o_note": owner, "pr": pr, "l": _clean(label, 80), "by": actor,
          "c": code}).rowcount
    if not n:
        raise DeviceError(["no device enrolled as " + code], status=404)
    db.commit()
    logger.info("device %s registered to %s by %s", code, owner, actor)
    return {"device_code": code, "registered_to": owner}


def people(db: Session, device_id: int, days: int = 30) -> list[dict[str, Any]]:
    """Everyone who filled in a handover on this device, most recent first.

    "Filled in" is the person holding it: the one named under Filled in by,
    or the operator when nobody else was."""
    rows = db.execute(text("""
        SELECT COALESCE(s.recorded_by_emp_id, s.operator_emp_id) AS emp_id,
               COALESCE(rp.display_name, rp.legal_name, op.display_name, op.legal_name) AS name,
               count(*) AS handovers, max(s.captured_at) AS last_at
          FROM hoto_session s
          LEFT JOIN operator ro ON ro.operator_id = s.recorded_by_operator_id
          LEFT JOIN party rp ON rp.party_id = ro.party_id
          LEFT JOIN operator oo ON oo.operator_id = s.operator_id
          LEFT JOIN party op ON op.party_id = oo.party_id
         WHERE s.device_id = :d
           AND s.received_at > now() - make_interval(days => :n)
         GROUP BY 1, 2
         ORDER BY max(s.captured_at) DESC
    """), {"d": device_id, "n": days}).mappings().all()
    return [dict(r) for r in rows]


# ── letting a tablet in ──────────────────────────────────────────────────────

# ── EVERY DEVICE REQUEST GETS A TIME LIMIT ──────────────────────────────────
# The tablet API faces the internet and shares the dashboard's workers and its
# database pool. The server's own statement_timeout is 0 -- no limit -- so one
# slow statement on a device path would hold a pooled connection for as long
# as it liked, and enough of them would starve the dashboard. Ten seconds is
# about three times the whole masters bundle (3-5 s on 10 Dec 2026, over
# dozens of statements), so nothing a tablet legitimately does comes near it.
#
# SET LOCAL, not SET: it ends with the transaction, so the limit can never
# leak into a pooled connection that the dashboard picks up next. That also
# means one SET is not enough -- the handlers commit part-way through (seen()
# does, for one) -- so it is set again at the start of every transaction this
# request's session opens.

DEVICE_STATEMENT_TIMEOUT_MS = 10_000


def limit_device_request(db: Session) -> None:
    """Cap every statement for the rest of this request's session."""
    sql = f"SET LOCAL statement_timeout = {int(DEVICE_STATEMENT_TIMEOUT_MS)}"

    def _each_transaction(session, transaction, connection):
        connection.exec_driver_sql(sql)

    # On this one session only: it is made for the request and closed after,
    # and the listener goes with it.
    event.listen(db, "after_begin", _each_transaction)
    if db.in_transaction():
        db.execute(text(sql))


def authenticate(db: Session, token: str | None) -> dict[str, Any]:
    """Resolve a device token, or refuse.

    ── FOUND BY ITS HASH, ONE ROW ───────────────────────────────────────────
    This used to read every device that had a token and compare each in turn,
    on every request a tablet made. That is one full read of the table per
    call from the internet, growing with the fleet. Now the presented token is
    hashed and looked up through the index migration 171 puts on token_hash.

    Looking up by the hash does not leak the stored value through timing in a
    way anyone can use: what the index compares is SHA-256 of whatever the
    caller sent, and nobody can choose an input to steer that towards a stored
    hash. The found row is still checked with `hmac.compare_digest`, which
    is what decides.

    ── A KEY THAT WAS NEVER COLLECTED IS NOT A KEY ──────────────────────────
    approve() leaves the new credential in `pending_token`, in the clear, for
    the device to collect, and claim() empties it in the same step as handing
    it over. So a row that still holds one has a credential that has not
    reached any device by the only route it legitimately can. Anyone
    presenting it read it from the database. Refused, with the same answer as
    an unknown token, so the refusal says nothing about why.

    ── NO MAXIMUM AGE, YET ───────────────────────────────────────────────────
    A collected key does not expire. The review asked for a maximum age with
    rotation, and it is right, but the tablets in the field (app 0.3.0) have no
    way to fetch a new key: expiring theirs would lock every one of them out
    at once, mid-shift, with handovers still on them. Rotation needs an app
    release first; `token_issued_at` is already there for when it comes.
    """
    if not token:
        raise DeviceError(["this endpoint is for enrolled devices and needs a device token"],
                          status=401)

    digest = _hash(token)
    r = db.execute(text("""
        SELECT device_id, device_code, label, profile, status, plant_id, token_hash,
               decided_reason, (pending_token IS NOT NULL) AS uncollected
          FROM hoto_device WHERE token_hash = :h
    """), {"h": digest}).mappings().first()

    unknown = DeviceError(["this device token is not recognised — the tablet may need "
                           "re-enrolling"], status=401)
    if not r or not hmac.compare_digest(r["token_hash"], digest):
        raise unknown
    if r["uncollected"]:
        logger.warning("device %s: its uncollected credential was presented -- "
                       "refused, it can only have come from the database",
                       r["device_code"])
        raise unknown
    if r["status"] == "SUSPENDED":
        why = (r["decided_reason"] or "").strip()
        raise DeviceError(
            [f"{r['device_code']} has been blocked by the office"
             + (f": {why}" if why else "")
             + ". Its handovers stay on it and go once it is unblocked."],
            status=403)
    if r["status"] != "ACTIVE":
        raise DeviceError(
            [f"{r['device_code']} is {r['status'].lower()}. "
             "Ask whoever administers HOTO to re-enable it."], status=403)
    return {k: r[k] for k in
            ("device_id", "device_code", "label", "profile", "plant_id")}


def seen(db: Session, device_id: int, app_version: str | None = None,
         synced: bool = False) -> None:
    """Record that a tablet called in. Best-effort: never fails a real request."""
    try:
        db.execute(text("""
            UPDATE hoto_device
               SET last_seen_at = now(),
                   last_sync_at = CASE WHEN :s THEN now() ELSE last_sync_at END,
                   app_version = COALESCE(:v, app_version)
             WHERE device_id = :d
        """), {"d": device_id, "v": app_version, "s": synced})
        db.commit()
    except Exception:                                        # noqa: BLE001
        logger.exception("could not record device %s calling in", device_id)
        db.rollback()


# ─────────────────────────────────────────────────────────────────────────────
# A DEVICE ASKS TO JOIN, AND THE OFFICE DECIDES  (migration 110)
#
# The flow above -- enrol(), which mints a token for a device that is not
# present and expects somebody to carry it -- is kept for the handful of places
# that genuinely want it (a bench test, a replacement tablet prepared before it
# leaves the office). It is no longer how a device joins.
#
# This is: the app registers itself, an approver sees what it is and says yes,
# and the app collects its own credential. Nobody types a token, and the
# approval carries a name and a time, which a command run against a database
# never did.
# ─────────────────────────────────────────────────────────────────────────────

import math
import re
import time
from datetime import datetime, timedelta, timezone

#: How long an approved-but-uncollected credential stays collectable. A device
#: that has not called in within this has probably not been handed out yet, and
#: a credential sitting in a row for a fortnight is a credential, not a hand-off.
PICKUP_HOURS = 48

#: How long a request may wait for an answer before it lapses, and how many may
#: wait at once. Registering is open to anyone who has the app, so without
#: these the approval queue is something a stranger can fill (review item 12).
#: Fifty is far more than the mine has ever had waiting -- the whole fleet is
#: under ten -- and a week is long enough for anyone who is actually expected.
PENDING_DAYS = 7
PENDING_MAX = 50

#: The device generates this and keeps it. It is NOT the credential -- it only
#: proves that the thing collecting the credential is the same installation
#: that asked for it, which is what stops anyone who learns a device code from
#: collecting somebody else's approval.
CLAIM_SECRET_MIN = 32

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _clean(v: str | None, limit: int) -> str | None:
    """Trim and cap. Everything here is self-reported by an unauthenticated
    caller, so nothing it says is allowed to be unbounded."""
    if v is None:
        return None
    v = str(v).strip()
    return v[:limit] or None


# ── A DEVICE'S FIRST NAME IS RANDOM, AND SAYABLE ────────────────────────────
# It was DEV-001, DEV-002 ... which tells anyone who registers how many devices
# there are and what the next one will be called (review item 12). Now it is
# four characters drawn at random, from an alphabet chosen to survive being
# read out over a phone: no 0/O, 1/I/L, 2/Z, 5/S, 8/B or 6/G that look alike,
# and none of B, C, D, E, G, P, V, Z, which all sound like "T" down a bad line,
# nor N, which sounds like M. Fifteen symbols, so about fifty thousand codes:
# plenty for a fleet of tens, with a clash simply drawn again.
#
# Codes already given out stay as they are. The approver can still rename a
# device at approval, which is when somebody knows what to call it.

_CODE_ALPHABET = "FHJKMRTWXY34679"
_CODE_LENGTH = 4


def _next_device_code(db: Session) -> str:
    """A new, unused DEV-xxxx, allocated by the server.

    The device does not choose its own name. It would mean two tablets could
    both arrive as "TAB-01" and the second would be refused, with nothing the
    person holding it could do about it.
    """
    for _ in range(25):
        code = "DEV-" + "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))
        taken = db.execute(text("SELECT 1 FROM hoto_device WHERE device_code = :c"),
                           {"c": code}).first()
        if not taken:
            return code
    # Twenty-five clashes in a row would need the space nearly full.
    raise DeviceError(["no free device code could be found. Tell IT."], status=503)


# ── WHAT LAPSES, AND WHAT HAPPENS TO IT ─────────────────────────────────────
# Two things wait on a person or a device, and neither may wait for ever.
#
# AN APPROVAL NOBODY COLLECTED. approve() leaves the credential in the clear in
# `pending_token` for the device to pick up within PICKUP_HOURS. Migration 119
# said it "expires regardless", but nothing ever cleared it: the window only
# stopped claim() from handing it over, and the plain credential stayed in the
# row for good, with its hash still accepted (review item 5). Now, once the
# window closes, the plain copy AND the hash are both erased and the device
# goes back to waiting, so the office has to approve it again -- with the
# pairing code, which means seeing the device. It keeps the code, name and
# settings the approver gave it, so approving again is one click and the code.
#
# A REQUEST NOBODY ANSWERED. After PENDING_DAYS it is closed as REJECTED, which
# is what the status check (migration 119) allows, with the reason saying it
# lapsed. It is told apart from a person's refusal by having no approver: a
# refusal always records who refused (reject() and the constraint
# hoto_device_approval_is_attributed). A lapsed request is not a decision, so
# the device may ask again -- see register() and claim().
#
# Done wherever the queue is looked at or added to -- the device checking, a
# device registering, the dashboard listing -- rather than on a timer, since
# there is no scheduler here to own one.

LAPSED_REASON = ("Nobody answered this request within 7 days, so it lapsed. "
                 "Ask again from the device.")


def _lapsed(row: Any) -> bool:
    """A request closed by time rather than by a person."""
    return row["status"] == "REJECTED" and row["approved_at"] is None


def expire_stale(db: Session) -> None:
    """Erase uncollected approvals past their window, and close unanswered
    requests past theirs. Commits only if it changed something."""
    took_back = db.execute(text("""
        UPDATE hoto_device
           SET pending_token = NULL, pending_token_expires_at = NULL,
               token_hash = NULL, token_issued_at = NULL,
               status = CASE WHEN status = 'ACTIVE' THEN 'PENDING' ELSE status END,
               -- Back in the queue as of now, or the week's limit below would
               -- close a request that has only just been put back.
               requested_at = CASE WHEN status = 'ACTIVE' THEN now() ELSE requested_at END,
               approved_by = NULL, approved_at = NULL,
               -- Every right-hand side here reads the row as it was, so this
               -- still names the approver being erased above.
               remarks = COALESCE(remarks || ' | ', '') || 'allowed by '
                         || COALESCE(approved_by, 'the office')
                         || ' but not collected within ' || CAST(:ph AS text) || ' hours, '
                         || 'so the credential was erased on '
                         || to_char(now(), 'DD Mon YYYY HH24:MI')
                         || CASE WHEN status = 'ACTIVE'
                                 THEN '; waiting to be allowed again' ELSE '' END
         WHERE pending_token IS NOT NULL
           AND (pending_token_expires_at IS NULL OR pending_token_expires_at <= now())
        RETURNING device_code
    """), {"ph": PICKUP_HOURS}).scalars().all()

    lapsed = db.execute(text("""
        UPDATE hoto_device
           SET status = 'REJECTED', decided_reason = :why,
               remarks = COALESCE(remarks || ' | ', '') || 'request lapsed unanswered on '
                         || to_char(now(), 'DD Mon YYYY')
         WHERE status = 'PENDING'
           AND COALESCE(requested_at, enrolled_at) < now() - make_interval(days => :d)
        RETURNING device_code
    """), {"why": LAPSED_REASON, "d": PENDING_DAYS}).scalars().all()

    if took_back or lapsed:
        db.commit()
    for c in took_back:
        logger.warning("device %s: approval not collected within %s hours; "
                       "its credential was erased", c, PICKUP_HOURS)
    for c in lapsed:
        logger.info("device %s: request lapsed after %s days unanswered", c, PENDING_DAYS)


def _check_queue_room(db: Session) -> None:
    """Refuse a new request when the queue is already full."""
    waiting = db.execute(text(
        "SELECT count(*) FROM hoto_device WHERE status = 'PENDING'")).scalar()
    if waiting >= PENDING_MAX:
        logger.warning("device registration refused: %s already waiting", waiting)
        raise DeviceError(
            [f"{waiting} devices are already waiting to be allowed, which is as many "
             "as the office takes at once. Ask the office to allow or turn down the "
             "waiting ones on the HOTO dashboard, under Devices, then ask again."],
            status=429)


def _waiting_message(status: str, code: str) -> str:
    if status == "PENDING":
        return ("Waiting to be allowed. Ask the office to approve " + code +
                " on the HOTO dashboard, under Devices.")
    if status == "SUSPENDED":
        return code + " has been blocked by the office. It can be unblocked from the dashboard."
    if status == "ACTIVE":
        return code + " is allowed."
    return code + " is " + status.lower() + "."


_EMP_RE = re.compile(r"^[A-Za-z0-9/-]{1,20}$")


# ── the pairing code (16 Nov) ────────────────────────────────────────────────
#
# Registering is open to anyone with the app, under any name, and two waiting
# requests look much alike on the dashboard. So a device waiting to be allowed
# shows a six-digit code, and the approver has to type it: proof that they are
# looking at that device, or talking to whoever holds it. The way a television
# or a Bluetooth headset is paired.
#
# Shown ONLY to the device -- in the answer to its own registration and its own
# checks, both of which prove its claim secret -- and never on the dashboard,
# which would defeat it. Derived, not stored: the claim secret's hash, signed
# with the server's key, so there is no new column and nothing to leak.

PAIR_MAX_WRONG = 5
PAIR_LOCK_S = 15 * 60
_pair_wrong: dict[str, list[float]] = {}


def pairing_code(claim_secret_hash: str | None) -> str | None:
    if not claim_secret_hash:
        return None
    from app.services.jwt_auth import _KEY          # the server's own secret
    mac = hmac.new(_KEY.encode(), ("pair:" + claim_secret_hash).encode(), "sha256").hexdigest()
    return str(int(mac, 16) % 1_000_000).zfill(6)


def _check_pairing(code: str, claim_secret_hash: str | None, typed: str | None) -> None:
    """Refuse an approval without the code on the device's screen. Five wrong
    tries lock that device's approval for fifteen minutes: the code is six
    digits, and guessing it is the attack it exists to stop."""
    now = time.monotonic()
    tries = [t for t in _pair_wrong.get(code, []) if now - t < PAIR_LOCK_S]
    _pair_wrong[code] = tries
    if len(tries) >= PAIR_MAX_WRONG:
        raise DeviceError([f"Too many wrong codes for {code}. Try again in 15 minutes, "
                           "with the code on the device's screen."], status=429)
    want = pairing_code(claim_secret_hash)
    got = re.sub(r"\D", "", typed or "")
    if not want or not hmac.compare_digest(want, got):
        tries.append(now)
        left = PAIR_MAX_WRONG - len(tries)
        raise DeviceError(
            [("Type the six-digit pairing code shown on the device. " if not got else
              f"That is not the code on {code}'s screen. ")
             + (f"{left} more {'try' if left == 1 else 'tries'} before it locks for 15 minutes."
                if got else "")], status=403)
    _pair_wrong.pop(code, None)


def _registered_to(name: str | None, emp: str | None) -> str | None:
    """"Akash Yadav (3101)": a person, and the number that tells two of the
    same name apart. Kept in requested_by_name -- no schema change, since
    development and production share the database -- and read back by
    _split_registered_to."""
    name = _clean(name, 80)
    emp = _clean(emp, 20)
    if not name:
        return None
    return f"{name} ({emp.upper()})" if emp else name


def _split_registered_to(v: str | None) -> tuple[str | None, str | None]:
    m = re.match(r"^(.*?)\s*\(([A-Za-z0-9/-]{1,20})\)$", (v or "").strip())
    return (m.group(1), m.group(2)) if m else ((v or None), None)


def register(db: Session, *, install_id: str, claim_secret: str,
             label: str | None = None, requested_by_name: str | None = None,
             requested_by_emp: str | None = None, own_device: bool | None = None,
             requested_note: str | None = None, platform: str | None = None,
             os_version: str | None = None, manufacturer: str | None = None,
             model: str | None = None, app_version: str | None = None,
             build_number: str | None = None) -> dict[str, Any]:
    """A device asks to be let in. Unauthenticated, and idempotent on install_id.

    Returns what the app should show whoever is holding it, and NEVER a
    credential: a PENDING row cannot hold one, which migration 110 enforces in
    the database rather than leaving to this function.
    """
    problems: list[str] = []
    # A body is whatever the caller sent; anything but a string is simply not
    # a valid id or secret, rather than a 500.
    install = str(install_id or "").strip().lower()
    claim_secret = claim_secret if isinstance(claim_secret, str) else ""
    if not _UUID_RE.match(install):
        problems.append("this installation did not send a valid id")
    if len(claim_secret or "") < CLAIM_SECRET_MIN:
        problems.append("this installation did not send a valid claim secret")
    who = _clean(requested_by_name, 80)
    if not who:
        problems.append("say who is asking for this device to be allowed")
    emp = _clean(requested_by_emp, 20)
    if emp and not _EMP_RE.match(emp):
        problems.append("an employee number is letters, digits, / or - only")
    if problems:
        raise DeviceError(problems)
    # Asked for 16 Nov: with employees registering their own phones, the office
    # has to be able to tell whose each one is. The number goes with the name.
    who = _registered_to(who, emp)

    facts = {
        "pf": _clean(platform, 12), "os": _clean(os_version, 40),
        "mk": _clean(manufacturer, 60), "md": _clean(model, 80),
        "av": _clean(app_version, 20), "bn": _clean(build_number, 24),
        "who": who, "note": _clean(requested_note, 500),
    }
    # What the device was actually told to call itself, if anything. Kept apart
    # from the fallback below so that a re-registration which sends no label
    # does not overwrite one an approver has already corrected.
    label_in = _clean(label, 80)

    # Nothing older than a week counts against the queue below.
    expire_stale(db)

    # One registration at a time from here to the commit, so two arriving
    # together cannot both squeeze under the cap, or draw the same code. Held
    # for milliseconds, and only by this function.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('hoto_device.register'))"))

    existing = db.execute(text("""
        SELECT device_id, device_code, status, claim_secret_hash, approved_at
          FROM hoto_device WHERE install_id = :i
    """), {"i": install}).mappings().first()

    if existing:
        # ── ONLY THE INSTALLATION THAT ASKED MAY ASK AGAIN ───────────────────
        # Everything below changes what the approver reads -- the name, the
        # owner, the note, the model -- and this used to do it for anyone who
        # sent the install id, whatever secret came with it (review L4). The app
        # always sends the secret it registered with, so for the real device
        # nothing changes; for anyone else it is a refusal, before any update.
        if not existing["claim_secret_hash"] or not hmac.compare_digest(
                existing["claim_secret_hash"], _hash(claim_secret)):
            db.rollback()
            logger.warning("register: wrong claim secret for install %s (%s)",
                           install, existing["device_code"])
            raise DeviceError(
                ["this installation cannot change that device's request"], status=403)

        # Asking twice is normal -- the app re-registers after a reinstall, and
        # while its request is still pending -- so this refreshes the facts
        # rather than creating a second row. It does NOT revive a device that
        # was turned down or stopped: that decision stands until a person
        # changes it. A request that merely LAPSED was never decided, so it
        # goes back in the queue -- if there is room.
        revive = _lapsed(existing)
        if existing["status"] in ("REJECTED", "REVOKED") and not revive:
            db.rollback()
            return {"device_code": existing["device_code"],
                    "status": existing["status"],
                    "message": ("This device was turned down. Speak to whoever "
                                "administers HOTO -- registering again will not "
                                "change it.")}
        if revive:
            try:
                _check_queue_room(db)
            except DeviceError:
                db.rollback()
                raise
        # COALESCE on every fact, not just the version. A device that asks
        # again while sending less than it did the first time -- an older
        # build, a permission it has since lost, a field the OS stopped
        # answering -- must not blank what the approver is looking at. Found
        # by the second registration in the flow test erasing the make and the
        # Android version the first one had supplied.
        status = db.execute(text("""
            UPDATE hoto_device
               SET label = COALESCE(:l, label),
                   platform = COALESCE(:pf, platform),
                   os_version = COALESCE(:os, os_version),
                   manufacturer = COALESCE(:mk, manufacturer),
                   model = COALESCE(:md, model),
                   app_version = COALESCE(:av, app_version),
                   build_number = COALESCE(:bn, build_number),
                   requested_by_name = COALESCE(:who, requested_by_name),
                   requested_note = COALESCE(:note, requested_note),
                   status = CASE WHEN :rv THEN 'PENDING' ELSE status END,
                   decided_reason = CASE WHEN :rv THEN NULL ELSE decided_reason END,
                   requested_at = CASE WHEN :rv THEN now()
                                       ELSE COALESCE(requested_at, now()) END,
                   remarks = CASE WHEN :rv THEN COALESCE(remarks || ' | ', '')
                                      || 'asked again on ' || to_char(now(), 'DD Mon YYYY')
                                  ELSE remarks END
             WHERE device_id = :d
            RETURNING status
        """), {**facts, "l": label_in, "d": existing["device_id"],
               "rv": revive}).scalar()
        db.commit()
        out_again = {"device_code": existing["device_code"], "status": status,
                     "message": _waiting_message(status, existing["device_code"])}
        # Its pairing code: the secret was proved above.
        if status == "PENDING":
            out_again["pairing_code"] = pairing_code(existing["claim_secret_hash"])
        return out_again

    try:
        _check_queue_room(db)
    except DeviceError:
        db.rollback()
        raise

    # A label nobody typed beats a blank one: the hardware name is what the
    # approver would have written anyway.
    label = label_in or " ".join(
        x for x in (facts["mk"], facts["md"]) if x) or ("device " + install[:8])

    code = _next_device_code(db)
    row = db.execute(text("""
        INSERT INTO hoto_device
            (device_code, label, profile, status, install_id, claim_secret_hash,
             platform, os_version, manufacturer, model, app_version, build_number,
             requested_at, requested_by_name, requested_note, enrolled_by)
        VALUES (:c, :l, :pr, 'PENDING', CAST(:i AS uuid), :cs,
                :pf, :os, :mk, :md, :av, :bn, now(), :who, :note, 'self-registered')
        RETURNING device_code, status
    """), {**facts, "c": code, "l": label, "i": install,
           # What the person said the device is. The approver can change it.
           "pr": "PERSONAL" if own_device else "COMPANY",
           "cs": _hash(claim_secret)}).mappings().first()
    db.commit()
    logger.info("device %s registered itself (%s %s) for %s",
                code, facts["mk"], facts["md"], who)
    return {"device_code": row["device_code"], "status": row["status"],
            "message": _waiting_message(row["status"], row["device_code"]),
            "pairing_code": pairing_code(_hash(claim_secret))}


def claim(db: Session, install_id: str, claim_secret: str) -> dict[str, Any]:
    """The app asking whether it has been allowed yet, and collecting if so.

    The credential is handed over exactly once and then erased from the row --
    see migration 110 for why it is briefly there at all.
    """
    # A body is whatever the caller sent; anything but a string is simply not
    # a valid id or secret, rather than a 500.
    install = str(install_id or "").strip().lower()
    claim_secret = claim_secret if isinstance(claim_secret, str) else ""
    if not _UUID_RE.match(install):
        raise DeviceError(["this installation did not send a valid id"], status=400)

    # Before reading the row, so an approval whose window has closed is
    # already back to waiting, and a request a week old already lapsed.
    expire_stale(db)

    row = db.execute(text("""
        SELECT device_id, device_code, label, profile, status, claim_secret_hash,
               pending_token, pending_token_expires_at, decided_reason,
               track_location, location_interval_s, approved_at
          FROM hoto_device WHERE install_id = CAST(:i AS uuid)
    """), {"i": install}).mappings().first()

    if not row:
        # Not an error worth showing: it means a reinstall, or a row an
        # administrator deleted. The app simply registers again.
        return {"status": "UNKNOWN",
                "message": "This device is not registered. It will ask again."}

    if not row["claim_secret_hash"] or not hmac.compare_digest(
            row["claim_secret_hash"], _hash(claim_secret or "")):
        # Someone knows a device code and is guessing. Say nothing useful.
        logger.warning("bad claim secret for install %s (%s)",
                       install, row["device_code"])
        raise DeviceError(
            ["this installation cannot collect that device's credential"], status=403)

    if _lapsed(row):
        # Answered as UNKNOWN on purpose. It is the one answer app 0.3.0 takes
        # as "show the form and ask again"; REJECTED would put it on a screen
        # that says asking again will not help, with nothing on the dashboard
        # to undo it. register() puts the same row back in the queue.
        return {"status": "UNKNOWN", "lapsed": True,
                "device_code": row["device_code"], "message": LAPSED_REASON}

    out: dict[str, Any] = {
        "device_code": row["device_code"], "label": row["label"],
        "profile": row["profile"], "status": row["status"],
        "track_location": row["track_location"],
        "location_interval_s": row["location_interval_s"],
        "message": _waiting_message(row["status"], row["device_code"]),
    }

    if row["status"] in ("REJECTED", "REVOKED", "SUSPENDED"):
        out["message"] = (row["decided_reason"] or "").strip() or out["message"]
        return out

    if row["status"] == "PENDING":
        out["pairing_code"] = pairing_code(row["claim_secret_hash"])
    if row["status"] != "ACTIVE":
        return out

    tok, expires = row["pending_token"], row["pending_token_expires_at"]
    if tok and expires and expires > datetime.now(timezone.utc):
        db.execute(text("""
            UPDATE hoto_device
               SET pending_token = NULL, pending_token_expires_at = NULL
             WHERE device_id = :d
        """), {"d": row["device_id"]})
        db.commit()
        logger.info("device %s collected its credential", row["device_code"])
        out["token"] = tok
        out["message"] = row["device_code"] + " is allowed. This device is ready."
        return out

    # Active, and nothing to collect: this install already holds the
    # credential and is just checking. (A pickup that expired never gets here:
    # expire_stale() above has already put the device back to waiting.)
    out["message"] = row["device_code"] + " is allowed."
    return out


def approve(db: Session, device_code: str, actor: str, *,
            label: str | None = None, new_code: str | None = None,
            profile: str | None = None, plant_id: int | None = None,
            location_id: int | None = None, track_location: bool | None = None,
            location_interval_s: int | None = None,
            reason: str | None = None,
            pairing: str | None = None) -> dict[str, Any]:
    """Let a registered device in. This is where a credential first exists.

    Only with the pairing code on the device's screen (see pairing_code)."""
    code = (device_code or "").strip().upper()
    row = db.execute(text("""
        SELECT device_id, device_code, status, install_id, claim_secret_hash
          FROM hoto_device WHERE device_code = :c
    """), {"c": code}).mappings().first()
    if not row:
        raise DeviceError(["no device registered as " + code], status=404)
    if row["status"] == "ACTIVE":
        raise DeviceError([code + " is already allowed"], status=409)
    if row["status"] == "REVOKED":
        raise DeviceError([code + " was revoked. Register it again from the device."],
                          status=409)
    if not row["install_id"]:
        raise DeviceError(
            [code + " was enrolled by hand and has no installation to collect a "
                    "credential. Re-issue its token instead."], status=409)
    if profile is not None and profile not in ("PERSONAL", "COMPANY"):
        raise DeviceError(["profile must be COMPANY (a shared tablet) or "
                           "PERSONAL (one person's phone)"])
    _check_pairing(code, row["claim_secret_hash"], pairing)

    wanted = _clean(new_code, 32)
    if wanted:
        wanted = wanted.upper()
        clash = db.execute(text("""
            SELECT 1 FROM hoto_device WHERE device_code = :c AND device_id <> :d
        """), {"c": wanted, "d": row["device_id"]}).first()
        if clash:
            raise DeviceError([wanted + " is already the code of another device"],
                              status=409)

    token = secrets.token_urlsafe(TOKEN_BYTES)
    out = db.execute(text("""
        UPDATE hoto_device
           SET status = 'ACTIVE',
               device_code = COALESCE(:nc, device_code),
               label = COALESCE(:l, label),
               profile = COALESCE(:pr, profile),
               plant_id = COALESCE(:pl, plant_id),
               location_id = COALESCE(:loc, location_id),
               track_location = COALESCE(:tl, track_location),
               location_interval_s = COALESCE(:iv, location_interval_s),
               token_hash = :h, token_issued_at = now(),
               pending_token = :t,
               pending_token_expires_at = now() + make_interval(hours => :ph),
               approved_by = :by, approved_at = now(),
               decided_reason = :why,
               revoked_by = NULL, revoked_at = NULL
         WHERE device_id = :d
        RETURNING device_code, label, profile, status, track_location,
                  location_interval_s, pending_token_expires_at, plant_id
    """), {"nc": wanted, "l": _clean(label, 80), "pr": profile, "pl": plant_id,
           "loc": location_id, "tl": track_location, "iv": location_interval_s,
           "h": _hash(token), "t": token, "ph": PICKUP_HOURS, "by": actor,
           "why": _clean(reason, 500), "d": row["device_id"]}).mappings().first()
    db.commit()
    logger.info("device %s approved by %s", out["device_code"], actor)

    note = (out["device_code"] + " will pick this up the next time it checks, "
            "usually within a minute. Nobody needs to type anything into it.")
    # ── A DEVICE WITH NO SITE READS EVERY SITE'S OPERATORS ───────────────────
    # Review item 9. The dashboard's approval card has no site picker today, so
    # requiring one here would make every approval fail; the site is set
    # afterwards, in the device list. Until it is, the approver is at least
    # told, in the note the card already shows, at the moment it matters.
    if out["plant_id"] is None:
        note += (" It has no site yet, so it will be sent every site's operators: "
                 "set its site in the device list.")
    return {**dict(out),
            "pending_token_expires_at": out["pending_token_expires_at"].isoformat(),
            # Deliberately NOT the token. The device collects its own, and an
            # approver who never sees it cannot pass it on by mistake.
            "note": note}


def reject(db: Session, device_code: str, actor: str, reason: str) -> dict[str, Any]:
    """Turn a registration down. The device is told, and stops asking."""
    code = (device_code or "").strip().upper()
    if not (reason or "").strip():
        raise DeviceError(["say why this device is being turned down — the device "
                           "shows this to whoever is holding it"])
    n = db.execute(text("""
        UPDATE hoto_device
           SET status = 'REJECTED', decided_reason = :r,
               approved_by = :by, approved_at = now(),
               token_hash = NULL, pending_token = NULL,
               pending_token_expires_at = NULL
         WHERE device_code = :c AND status = 'PENDING'
    """), {"c": code, "r": _clean(reason, 500), "by": actor}).rowcount
    if not n:
        raise DeviceError(["no device is waiting for approval as " + code], status=404)
    db.commit()
    logger.info("device %s turned down by %s: %s", code, actor, reason)
    return {"device_code": code, "status": "REJECTED"}


def set_tracking(db: Session, device_code: str, actor: str, *,
                 track_location: bool,
                 location_interval_s: int | None = None) -> dict[str, Any]:
    """Whether a device reports where it is, and how often.

    Per device on purpose. A COMPANY tablet bolted in a cab and a worker's own
    PERSONAL phone are not the same consent question, and the mine has to be
    able to answer them differently without shipping a build.
    """
    code = (device_code or "").strip().upper()
    iv = location_interval_s
    if iv is not None and not (30 <= int(iv) <= 7200):
        raise DeviceError(["a device can report between every 30 seconds and "
                           "every two hours"])
    row = db.execute(text("""
        UPDATE hoto_device
           SET track_location = :t,
               location_interval_s = COALESCE(:iv, location_interval_s)
         WHERE device_code = :c
        RETURNING device_code, track_location, location_interval_s
    """), {"c": code, "t": track_location, "iv": iv}).mappings().first()
    if not row:
        raise DeviceError(["no device enrolled as " + code], status=404)
    db.commit()
    logger.info("device %s tracking set to %s by %s", code, track_location, actor)
    return dict(row)


# ── where a device has been ─────────────────────────────────────────────────

#: How far ahead of the server's clock a fix may be (a tablet's clock drifts a
#: little), and how old a fix may be and still be worth a row (a tablet out of
#: signal for a month has nothing useful to say about where it was).
FIX_AHEAD_S = 5 * 60
FIX_MAX_AGE_DAYS = 30


def record_locations(db: Session, device_id: int,
                     fixes: list[dict[str, Any]]) -> dict[str, Any]:
    """Store a batch of position fixes from one device.

    A device out of signal buffers and sends the lot at once, so this takes a
    batch and is idempotent on each fix's `client_uuid`: a batch resent after a
    dropped connection does not double the track.
    """
    if not isinstance(fixes, list):
        raise DeviceError(["expected a list of fixes"], status=400)
    if len(fixes) > 500:
        # A device holding a month of buffered track sends it in pages, rather
        # than one request that times out halfway and is retried forever.
        raise DeviceError(["send at most 500 fixes at a time"], status=413)

    # ── EVERY BAD FIX IS DROPPED ON ITS OWN ──────────────────────────────────
    # Review L10. `recorded_at` went to the database as whatever string arrived,
    # so one the database could not read failed the whole batch with a 500 --
    # which the app retries, so one bad fix blocked every fix behind it for
    # good. And any time at all was accepted, so a fix from a tablet whose
    # clock had jumped a year ahead became "where it is now" for a year, since
    # that position only ever moves forward.
    #
    # Now each fix's time is read here, and one that cannot be read, is more
    # than FIX_AHEAD_S in the future, or older than FIX_MAX_AGE_DAYS, is
    # skipped and counted, and the rest of the batch goes in. The app sends
    # ISO 8601 in UTC (toISOString), which is read exactly as before. A time
    # with no zone is read in the database's zone, which is what the database
    # did with one before. The numeric extras are bounded to their columns for
    # the same reason: one wild speed must not cost the batch.
    now = db.execute(text("SELECT now()")).scalar()
    earliest = now - timedelta(days=FIX_MAX_AGE_DAYS)
    latest = now + timedelta(seconds=FIX_AHEAD_S)

    def _when(v: Any) -> datetime | None:
        if not isinstance(v, str) or not v.strip() or len(v) > 40:
            return None
        try:
            at = datetime.fromisoformat(v.strip())
        except ValueError:
            return None
        if at.tzinfo is None:
            at = at.replace(tzinfo=now.tzinfo)
        return at if earliest <= at <= latest else None

    def _num(f: dict[str, Any], k: str, bound: float | None = None) -> float | None:
        v = f.get(k)
        try:
            x = None if v is None else float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        if x is None or not math.isfinite(x) or (bound is not None and abs(x) >= bound):
            return None
        return x

    stored = 0
    skipped = 0
    bad_time = 0
    newest: dict[str, Any] | None = None

    for f in fixes:
        if not isinstance(f, dict):
            skipped += 1
            continue
        lat, lon = _num(f, "lat"), _num(f, "lon")
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            skipped += 1
            continue
        rec = _when(f.get("recorded_at"))
        if rec is None:
            skipped += 1
            bad_time += 1
            continue

        cu = str(f.get("client_uuid") or "").strip().lower()
        if cu and not _UUID_RE.match(cu):
            cu = ""

        src = str(f.get("source") or "BACKGROUND").upper()
        if src not in ("BACKGROUND", "FOREGROUND", "CAPTURE"):
            src = "BACKGROUND"

        bat = _num(f, "battery_pct")
        bat = None if bat is None else max(0, min(100, int(bat)))

        chg = f.get("is_charging")
        chg = None if chg is None else bool(chg)

        # Bounds are the columns' own (numeric(7,1), (6,2), (5,1)), less a
        # margin for rounding; past them the value is dropped, not the fix.
        acc = _num(f, "accuracy_m", 999_999)
        row = db.execute(text("""
            INSERT INTO hoto_device_location
                (device_id, recorded_at, lat, lon, accuracy_m, altitude_m,
                 speed_mps, heading, battery_pct, is_charging, source, client_uuid)
            VALUES (:d, CAST(:rec AS timestamptz), :lat, :lon, :acc, :alt,
                    :spd, :hdg, :bat, :chg, :src,
                    CASE WHEN :cu = '' THEN NULL ELSE CAST(:cu AS uuid) END)
            ON CONFLICT (client_uuid) DO NOTHING
            RETURNING ping_id, recorded_at
        """), {"d": device_id, "rec": rec, "lat": lat, "lon": lon,
               "acc": acc, "alt": _num(f, "altitude_m", 999_999),
               "spd": _num(f, "speed_mps", 9_999), "hdg": _num(f, "heading", 9_999),
               "bat": bat, "chg": chg, "src": src, "cu": cu}).mappings().first()
        if row:
            stored += 1
            if newest is None or row["recorded_at"] > newest["recorded_at"]:
                newest = {"recorded_at": row["recorded_at"], "lat": lat, "lon": lon,
                          "acc": acc, "bat": bat, "chg": chg}

    if bad_time:
        # Usually a tablet whose clock is wrong. Worth a line, since the track
        # it is not sending is otherwise invisible.
        logger.warning("device %s: %s of %s fixes skipped for an unreadable or "
                       "out-of-range time", device_id, bad_time, len(fixes))

    if newest:
        # Only ever moves forward. A late-arriving old fix from a device that
        # was out of signal must not drag "where is it now" backwards. The one
        # exception is a stored time that is itself in the future, which can
        # only have come from a bad clock before fixes were checked: left, it
        # would keep this position frozen until that date.
        db.execute(text("""
            UPDATE hoto_device
               SET last_location_at = :at, last_lat = :lat, last_lon = :lon,
                   last_accuracy_m = :acc,
                   last_battery_pct = COALESCE(:bat, last_battery_pct),
                   last_is_charging = COALESCE(:chg, last_is_charging)
             WHERE device_id = :d
               AND (last_location_at IS NULL OR last_location_at < :at
                    OR last_location_at > now() + make_interval(secs => :ahead))
        """), {"d": device_id, "at": newest["recorded_at"], "lat": newest["lat"],
               "lon": newest["lon"], "acc": newest["acc"], "bat": newest["bat"],
               "chg": newest["chg"], "ahead": FIX_AHEAD_S})
    db.commit()
    return {"stored": stored, "skipped": skipped,
            "duplicates": max(0, len(fixes) - stored - skipped)}


def track(db: Session, device_code: str, *, hours: int = 24,
          limit: int = 500) -> dict[str, Any]:
    """One device's recent track, newest first."""
    code = (device_code or "").strip().upper()
    dev_row = db.execute(text("""
        SELECT device_id, device_code, label, status, model, manufacturer,
               last_seen_at, last_location_at, last_lat, last_lon,
               last_accuracy_m, last_battery_pct, last_is_charging,
               track_location, location_interval_s,
               -- for blocking (16 Nov): why it is in the state it is in, its
               -- history, and when it last sent anything
               decided_reason, remarks, last_sync_at, revoked_by, revoked_at,
               -- whose it is (16 Nov)
               profile, requested_by_name, requested_note, approved_by, approved_at
          FROM hoto_device WHERE device_code = :c
    """), {"c": code}).mappings().first()
    if not dev_row:
        raise DeviceError(["no device enrolled as " + code], status=404)

    hours = max(1, min(int(hours or 24), 24 * 30))
    limit = max(1, min(int(limit or 500), 2000))
    rows = db.execute(text("""
        SELECT recorded_at, received_at, lat, lon, accuracy_m, speed_mps,
               heading, battery_pct, is_charging, source
          FROM hoto_device_location
         WHERE device_id = :d
           AND recorded_at >= now() - make_interval(hours => :h)
         ORDER BY recorded_at DESC
         LIMIT :lim
    """), {"d": dev_row["device_id"], "h": hours, "lim": limit}).mappings().all()

    device = dict(dev_row)
    device["registered_to_name"], device["registered_to_emp"] = \
        _split_registered_to(device.get("requested_by_name"))
    return {"device": device, "hours": hours,
            "fixes": [dict(r) for r in rows],
            # who has filled in handovers on it, 30 days (16 Nov)
            "people": people(db, dev_row["device_id"])}


def tracking_settings(db: Session, device_id: int) -> dict[str, Any]:
    """What this device should be doing about location, right now.

    Read on every hello so a setting changed in the dashboard reaches the
    device by itself. A device that cannot read its settings keeps the ones it
    has rather than falling back to tracking -- the safer direction when the
    question is whether to follow somebody around.
    """
    row = db.execute(text("""
        SELECT track_location, location_interval_s
          FROM hoto_device WHERE device_id = :d
    """), {"d": device_id}).mappings().first()
    if not row:
        return {"track_location": False, "location_interval_s": 300}
    return dict(row)


def set_site(db: Session, device_code: str, actor: str, *,
             plant_id: int | None) -> dict[str, Any]:
    """Assign the site a device belongs to.

    ── WHY THIS EXISTS ──────────────────────────────────────────────────────
    A device's plant decides which operators it may identify. Until the
    operator query was scoped, that column did nothing, so nobody ever set it
    and every enrolled tablet now has it NULL -- which is exactly why the
    unscoped case has to stay usable rather than returning nothing.

    Setting it here is what closes the hole for an existing device. New
    devices take it at approval.
    """
    row = db.execute(text("""
        SELECT device_id, device_code, status FROM hoto_device
         WHERE device_code = :c
    """), {"c": device_code}).mappings().first()
    if not row:
        raise DeviceError([f"no such device: {device_code}"], status=404)

    if plant_id is not None:
        exists = db.execute(text("SELECT 1 FROM plant WHERE plant_id = :p"),
                            {"p": plant_id}).scalar()
        if not exists:
            raise DeviceError([f"no such site: {plant_id}"])

    db.execute(text("""
        UPDATE hoto_device
           -- hoto_device has no updated_by/updated_at columns; the change is
           -- recorded in remarks rather than inventing a schema change for it.
           SET plant_id = :p,
               remarks = concat_ws(' | ', remarks,
                                   concat('site set by ', CAST(:by AS text), ' on ',
                                          to_char(now(), 'DD Mon YYYY')))
         WHERE device_id = :d
    """), {"p": plant_id, "by": actor, "d": row["device_id"]})
    db.commit()

    # The device does not learn this until its next sync, and its cache still
    # holds whatever it was given before. Said out loud rather than implied:
    # revoking breadth does not reach back into a tablet already carrying it.
    return {"device_code": device_code, "plant_id": plant_id,
            "note": ("The device applies this at its next sync. Operators it "
                     "already cached stay on it until then.")}
