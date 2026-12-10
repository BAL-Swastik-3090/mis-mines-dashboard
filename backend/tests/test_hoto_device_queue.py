"""The queue of devices asking to be allowed: bounded, self-clearing, and only the asker may change a request.

── WHY THIS FILE EXISTS ──────────────────────────────────────────────────────
From the pre-VAPT review of 10 Dec 2026. Registering is open to anyone with
the app, so (item 12) the queue had no cap and nothing in it ever expired, and
device codes were sequential -- DEV-001, DEV-002 -- telling anyone how many
there are and what comes next. And (L4) registering again with somebody
else's install id rewrote that request's name, owner and model, with no check
of the claim secret. These tests register devices for the purpose and remove
them afterwards.

Run: python tests/test_hoto_device_queue.py
"""
import os
import re
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text                                   # noqa: E402
from app.minehub_db import get_minehub_db                     # noqa: E402
from app.services import hoto_devices as dvc                  # noqa: E402

ok = True
A, B, C, D, E = (str(uuid.uuid4()) for _ in range(5))
SA, SB, SC, SD, SE = ("a" * 40, "b" * 40, "c" * 40, "d" * 40, "e" * 40)
CODE_RE = re.compile(r"^DEV-[FHJKMRTWXY34679]{4}$")


def check(name, got, want):
    global ok
    good = got == want
    ok = ok and good
    print(f"  {'PASS' if good else 'FAIL'}  {name}")
    if not good:
        print(f"        got {got!r}, wanted {want!r}")


def refusal(fn, *a, **kw):
    try:
        fn(*a, **kw)
        return None
    except dvc.DeviceError as e:
        db.rollback()
        return e


def row(install):
    return db.execute(text("""
        SELECT device_code, status, requested_by_name, model, decided_reason,
               approved_by, approved_at, remarks,
               requested_at > now() - interval '1 minute' AS fresh
          FROM hoto_device WHERE install_id = CAST(:i AS uuid)"""), {"i": install}).mappings().first()


def waiting():
    n = db.execute(text("SELECT count(*) FROM hoto_device WHERE status = 'PENDING'")).scalar()
    db.rollback()
    return n


def age(install, days):
    db.execute(text("""UPDATE hoto_device SET requested_at = now() - make_interval(days => :d)
                        WHERE install_id = CAST(:i AS uuid)"""), {"i": install, "d": days})
    db.commit()


db = next(get_minehub_db())
keep_max = dvc.PENDING_MAX
legacy = db.execute(text(r"SELECT array_agg(device_code ORDER BY device_code) FROM hoto_device "
                         r"WHERE device_code ~ '^DEV-[0-9]+$'")).scalar()
db.rollback()
try:
    print("a new device is given a random, sayable code")
    a = dvc.register(db, install_id=A, claim_secret=SA, requested_by_name="Queue Test A",
                     model="Phone A")
    b = dvc.register(db, install_id=B, claim_secret=SB, requested_by_name="Queue Test B")
    check("DEV- and four characters from the readable set",
          (bool(CODE_RE.match(a["device_code"])), bool(CODE_RE.match(b["device_code"]))),
          (True, True))
    check("two devices, two codes", a["device_code"] != b["device_code"], True)
    check("the codes already given out are unchanged",
          db.execute(text(r"SELECT array_agg(device_code ORDER BY device_code) FROM hoto_device "
                          r"WHERE device_code ~ '^DEV-[0-9]+$'")).scalar(), legacy)
    db.rollback()

    print("only the installation that asked may change its request")
    e = refusal(dvc.register, db, install_id=A, claim_secret="x" * 40,
                requested_by_name="Somebody Else", model="Other Phone")
    check("someone else with its install id is refused", e and e.status, 403)
    r = row(A)
    check("and nothing about the request changed", (r["requested_by_name"], r["model"]),
          ("Queue Test A", "Phone A"))
    again = dvc.register(db, install_id=A, claim_secret=SA, requested_by_name="Queue Test A",
                         model="Phone A2")
    check("the device itself may ask again", (again["status"], row(A)["model"]),
          ("PENDING", "Phone A2"))
    check("and is given its pairing code", again.get("pairing_code"),
          dvc.pairing_code(dvc._hash(SA)))

    print("the queue has a limit")
    dvc.PENDING_MAX = waiting() + 1
    c = dvc.register(db, install_id=C, claim_secret=SC, requested_by_name="Queue Test C")
    check("a request is taken while there is room", c["status"], "PENDING")
    e = refusal(dvc.register, db, install_id=D, claim_secret=SD, requested_by_name="Queue Test D")
    check("refused with 429 once it is full", e and e.status, 429)
    check("saying what to do about it", "Ask the office to allow or turn down" in (e.problems[0] if e else ""),
          True)
    check("and nothing was added", row(D), None)
    again = dvc.register(db, install_id=A, claim_secret=SA, requested_by_name="Queue Test A")
    check("a device already waiting may still ask again", again["status"], "PENDING")
    dvc.PENDING_MAX = keep_max

    print("a request nobody answers lapses after a week")
    age(C, 8)
    got = dvc.claim(db, C, SC)
    check("the device is told to ask again, as app 0.3.0 understands it",
          (got["status"], got.get("lapsed")), ("UNKNOWN", True))
    r = row(C)
    check("closed as REJECTED, with no approver", (r["status"], r["approved_by"], r["approved_at"]),
          ("REJECTED", None, None))
    check("the reason says it lapsed", r["decided_reason"], dvc.LAPSED_REASON)
    check("and so does its history", "request lapsed unanswered" in (r["remarks"] or ""), True)

    print("asking again puts it back in the queue, if there is room")
    dvc.PENDING_MAX = waiting()
    e = refusal(dvc.register, db, install_id=C, claim_secret=SC, requested_by_name="Queue Test C")
    check("not while the queue is full", (e and e.status, row(C)["status"]), (429, "REJECTED"))
    dvc.PENDING_MAX = keep_max
    back = dvc.register(db, install_id=C, claim_secret=SC, requested_by_name="Queue Test C")
    check("then waiting again, under the same code", (back["status"], back["device_code"]),
          ("PENDING", c["device_code"]))
    check("with the same pairing code", back.get("pairing_code"), dvc.pairing_code(dvc._hash(SC)))
    r = row(C)
    check("as of now, with the lapse cleared", (r["fresh"], r["decided_reason"]), (True, None))

    print("the dashboard's list lapses old requests too")
    age(B, 8)
    d = next(x for x in dvc.listing(db) if x["device_code"] == b["device_code"])
    check("shown closed, not waiting", d["status"], "REJECTED")

    print("a person's refusal is not a lapse, and still stands")
    e_ = dvc.register(db, install_id=E, claim_secret=SE, requested_by_name="Queue Test E")
    dvc.reject(db, e_["device_code"], "test", "not one of ours")
    again = dvc.register(db, install_id=E, claim_secret=SE, requested_by_name="Queue Test E")
    check("registering again does not revive it", again["status"], "REJECTED")
    got = dvc.claim(db, E, SE)
    check("and the device is shown the refusal", (got["status"], got["message"]),
          ("REJECTED", "not one of ours"))
finally:
    dvc.PENDING_MAX = keep_max
    db.rollback()
    dvc._pair_wrong.clear()
    db.execute(text("DELETE FROM hoto_device WHERE install_id IN "
                    "(CAST(:a AS uuid), CAST(:b AS uuid), CAST(:c AS uuid), CAST(:d AS uuid), CAST(:e AS uuid))"),
               {"a": A, "b": B, "c": C, "d": D, "e": E})
    db.commit()

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
