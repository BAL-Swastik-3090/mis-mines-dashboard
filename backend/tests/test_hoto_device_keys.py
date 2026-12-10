"""A tablet's key: found by its hash, refused until collected, and erased if never collected.

── WHY THIS FILE EXISTS ──────────────────────────────────────────────────────
From the pre-VAPT review of 10 Dec 2026. Item 4: every tablet request read the
whole device table to find its key, with no time limit on anything it ran.
Item 5: an approval nobody collected left the key in the row in plain text for
good, and its hash went on being accepted -- migration 119 said it "expires
regardless", and nothing made it. These tests register and enrol devices for
the purpose and remove them afterwards.

Run: python tests/test_hoto_device_keys.py
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import Depends, FastAPI                          # noqa: E402
from fastapi.testclient import TestClient                     # noqa: E402
from sqlalchemy import text                                   # noqa: E402
from sqlalchemy.exc import OperationalError                   # noqa: E402
from app.minehub_db import get_minehub_db, SessionLocal       # noqa: E402
from app.routers import hoto_device as router_mod             # noqa: E402
from app.services import hoto_devices as dvc                  # noqa: E402

ok = True
CODE = "TEST-KEYS-01"
K, L, M, N = (str(uuid.uuid4()) for _ in range(4))
SECRET = "k" * 40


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
        SELECT device_code, status, token_hash, pending_token, approved_by,
               approved_at, remarks, requested_at > now() - interval '1 minute' AS fresh
          FROM hoto_device WHERE install_id = CAST(:i AS uuid)"""), {"i": install}).mappings().first()


def approved(install):
    """Register, then approve with the code on its screen. The code it now has."""
    code = dvc.register(db, install_id=install, claim_secret=SECRET,
                        requested_by_name="Keys Test")["device_code"]
    dvc.approve(db, code, "test", pairing=dvc.pairing_code(dvc._hash(SECRET)))
    return code


def pending_token(install):
    return db.execute(text("SELECT pending_token FROM hoto_device WHERE install_id = CAST(:i AS uuid)"),
                      {"i": install}).scalar()


def lapse_pickup(install):
    db.execute(text("""UPDATE hoto_device SET pending_token_expires_at = now() - interval '1 minute'
                        WHERE install_id = CAST(:i AS uuid)"""), {"i": install})
    db.commit()


db = next(get_minehub_db())
db.execute(text("DELETE FROM hoto_device WHERE device_code = :c"), {"c": CODE})
db.commit()
try:
    print("a key is found by its hash")
    token = dvc.enrol(db, device_code=CODE, label="test tablet, removed by the test",
                      profile="COMPANY", actor="test")["token"]
    check("its own key lets it in", dvc.authenticate(db, token)["device_code"], CODE)
    e = refusal(dvc.authenticate, db, token + "x")
    check("a different key is refused", e and e.status, 401)
    e = refusal(dvc.authenticate, db, "")
    check("no key is refused", e and e.status, 401)
    # The table is small enough that the planner would scan it anyway; with
    # scans off it shows whether the index is there to use.
    db.execute(text("SET LOCAL enable_seqscan = off"))
    plan = db.execute(text("""
        EXPLAIN SELECT device_id FROM hoto_device WHERE token_hash = 'x'""")).scalars().all()
    db.rollback()
    check("through the index migration 171 adds",
          any("hoto_device_token_hash_key" in p for p in plan), True)

    print("every statement of a device request has a time limit")
    s = SessionLocal()
    try:
        dvc.limit_device_request(s)
        check("set from the first statement", s.execute(text("SHOW statement_timeout")).scalar(), "10s")
        s.commit()
        check("and again after a commit", s.execute(text("SHOW statement_timeout")).scalar(), "10s")
        s.rollback()
    finally:
        s.close()
    s = SessionLocal()
    try:
        check("but not on a session that is not a device's",
              s.execute(text("SHOW statement_timeout")).scalar(), "0")
    finally:
        s.close()
    keep = dvc.DEVICE_STATEMENT_TIMEOUT_MS
    dvc.DEVICE_STATEMENT_TIMEOUT_MS = 300
    s = SessionLocal()
    try:
        dvc.limit_device_request(s)
        try:
            s.execute(text("SELECT pg_sleep(2)"))
            stopped = False
        except OperationalError as ex:
            stopped = "statement timeout" in str(ex)
        check("a statement that runs too long is stopped", stopped, True)
    finally:
        s.close()
        dvc.DEVICE_STATEMENT_TIMEOUT_MS = keep

    print("an approval's key works only once the device has collected it")
    code_k = approved(K)
    plain = pending_token(K)
    check("the approval leaves a key to collect", plain is not None, True)
    e = refusal(dvc.authenticate, db, plain)
    check("refused while it sits uncollected", e and e.status, 401)
    check("with the same answer as an unknown key", "not recognised" in (e.problems[0] if e else ""), True)
    got = dvc.claim(db, K, SECRET)
    check("the device collects it", got.get("token"), plain)
    check("and then it works", dvc.authenticate(db, plain)["device_code"], code_k)
    check("the plain copy is gone", pending_token(K), None)

    print("an approval nobody collects in time is taken back")
    code_l = approved(L)
    plain_l = pending_token(L)
    lapse_pickup(L)
    e = refusal(dvc.authenticate, db, plain_l)
    check("its key does not work", e and e.status, 401)
    got = dvc.claim(db, L, SECRET)
    check("the device is told to wait again", got["status"], "PENDING")
    check("and given nothing", "token" in got, False)
    check("with its pairing code, so it can be allowed again",
          got.get("pairing_code"), dvc.pairing_code(dvc._hash(SECRET)))
    r = row(L)
    check("both copies of the key are erased", (r["token_hash"], r["pending_token"]), (None, None))
    check("the approval is undone", (r["approved_by"], r["approved_at"]), (None, None))
    check("it is back in the queue as of now", r["fresh"], True)
    check("its history says why", "not collected within 48 hours" in (r["remarks"] or ""), True)
    check("it keeps the code it was given", r["device_code"], code_l)
    dvc.approve(db, code_l, "test", pairing=dvc.pairing_code(dvc._hash(SECRET)))
    fresh = dvc.claim(db, L, SECRET).get("token")
    check("approving again works as the first time", dvc.authenticate(db, fresh)["device_code"], code_l)

    print("the dashboard's list takes it back too")
    approved(M)
    lapse_pickup(M)
    d = next(x for x in dvc.listing(db) if x["device_code"] == row(M)["device_code"])
    check("shown waiting, with nothing to collect", (d["status"], d["awaiting_pickup"]),
          ("PENDING", False))

    print("re-issuing or retiring a device does not leave an approval behind")
    code_n = approved(N)
    again = dvc.reissue(db, code_n, "test")["token"]
    check("a re-issued key works", dvc.authenticate(db, again)["device_code"], code_n)
    check("and the uncollected one is gone", pending_token(N), None)
    # Retiring one whose approval is still waiting to be collected.
    db.execute(text("""UPDATE hoto_device SET pending_token = 'left-behind',
                              pending_token_expires_at = now() + interval '1 hour'
                        WHERE install_id = CAST(:i AS uuid)"""), {"i": N})
    db.commit()
    dvc.revoke(db, code_n, "test", "test")
    check("a retired device holds no key", (row(N)["token_hash"], row(N)["pending_token"]), (None, None))

    print("an approval without a site says so")
    # M is waiting again: the list above took its uncollected approval back.
    out = dvc.approve(db, row(M)["device_code"], "test", pairing=dvc.pairing_code(dvc._hash(SECRET)))
    check("the note tells the approver to set one", "It has no site yet" in out["note"], True)

    print("through the endpoints the app calls")
    app = FastAPI()
    app.include_router(router_mod.router)

    @app.get("/probe")
    def probe(device: dict = Depends(router_mod._device), s=Depends(get_minehub_db)):
        first = s.execute(text("SHOW statement_timeout")).scalar()
        s.commit()
        return {"first": first, "after_commit": s.execute(text("SHOW statement_timeout")).scalar()}

    web = TestClient(app, raise_server_exceptions=False)
    H = {"X-HOTO-Device": token}
    r = web.post("/api/hoto/device/hello", data={"app_version": "0.3.0"}, headers=H)
    check("hello, with the key, as app 0.3.0 sends it", (r.status_code, r.json().get("device_code")),
          (200, CODE))
    r = web.get("/probe", headers=H)
    check("the handler runs under the limit, after a commit too", r.json(),
          {"first": "10s", "after_commit": "10s"})
    plain_m = pending_token(M)
    r = web.post("/api/hoto/device/hello", headers={"X-HOTO-Device": plain_m})
    check("an uncollected key is refused at the door", r.status_code, 401)
    r = web.post("/api/hoto/device/claim", json={"install_id": M, "claim_secret": SECRET})
    check("the app collects it as it always has", r.json().get("token"), plain_m)
    r = web.post("/api/hoto/device/claim", json={"install_id": 12345, "claim_secret": None})
    check("a claim with the wrong types is a 400, not a 500", r.status_code, 400)
    r = web.post("/api/hoto/device/register", json={"install_id": ["x"], "claim_secret": 7,
                                                     "requested_by_name": "x"})
    check("so is a registration (422)", r.status_code, 422)
finally:
    db.rollback()
    dvc._pair_wrong.clear()
    db.execute(text("DELETE FROM hoto_device WHERE device_code = :c "
                    "OR install_id IN (CAST(:k AS uuid), CAST(:l AS uuid), CAST(:m AS uuid), CAST(:n AS uuid))"),
               {"c": CODE, "k": K, "l": L, "m": M, "n": N})
    db.commit()

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
