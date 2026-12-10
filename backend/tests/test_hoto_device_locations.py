"""A position fix with a bad time is dropped on its own, and cannot freeze "where it is now".

── WHY THIS FILE EXISTS ──────────────────────────────────────────────────────
From the pre-VAPT review of 10 Dec 2026, L10. A fix's `recorded_at` went to the
database as whatever string arrived: one the database could not read failed
the whole batch with a 500, which the app retries -- so one bad fix blocked
every fix behind it. And any time was accepted, so a fix dated a year ahead
became the device's current position for a year, since that only moves
forward. These tests enrol a tablet for the purpose and remove it afterwards.

Run: python tests/test_hoto_device_locations.py
"""
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI                                   # noqa: E402
from fastapi.testclient import TestClient                     # noqa: E402
from sqlalchemy import text                                   # noqa: E402
from app.minehub_db import get_minehub_db                     # noqa: E402
from app.routers import hoto_device as router_mod             # noqa: E402
from app.services import hoto_devices as dvc                  # noqa: E402

ok = True
CODE = "TEST-LOC-01"


def check(name, got, want):
    global ok
    good = got == want
    ok = ok and good
    print(f"  {'PASS' if good else 'FAIL'}  {name}")
    if not good:
        print(f"        got {got!r}, wanted {want!r}")


def iso(dt):
    """As the app writes it: new Date(...).toISOString()."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + \
        f"{dt.microsecond // 1000:03d}Z"


def fix(at, **kw):
    return {"client_uuid": str(uuid.uuid4()), "recorded_at": at, "lat": 21.03, "lon": 85.75,
            "accuracy_m": 8.0, "battery_pct": 70, "is_charging": False, "source": "BACKGROUND", **kw}


db = next(get_minehub_db())
db.execute(text("DELETE FROM hoto_device WHERE device_code = :c"), {"c": CODE})
db.commit()
token = dvc.enrol(db, device_code=CODE, label="test tablet, removed by the test",
                  profile="COMPANY", actor="test")["token"]
dev_id = dvc.authenticate(db, token)["device_id"]
db.rollback()


def last_at():
    v = db.execute(text("SELECT last_location_at FROM hoto_device WHERE device_id = :d"),
                   {"d": dev_id}).scalar()
    db.rollback()
    return v


try:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    print("a batch with bad times in it")
    soon = now + timedelta(minutes=2)
    naive_ist = (now - timedelta(minutes=1)).astimezone(timezone(timedelta(hours=5, minutes=30)))
    batch = [
        fix(iso(now)),                                         # stored
        fix(iso(soon)),                                        # stored: within 5 minutes
        fix(iso(now - timedelta(days=10))),                    # stored
        fix(naive_ist.replace(tzinfo=None).isoformat()),       # stored, read as IST
        fix(iso(now), accuracy_m=1e9, speed_mps=float("nan"),  # stored, extras dropped
            heading=1e12, battery_pct=float("inf")),
        fix(iso(now + timedelta(hours=1))),                    # skipped: future
        fix(iso(now + timedelta(days=365))),                   # skipped: a year ahead
        fix(iso(now - timedelta(days=40))),                    # skipped: too old
        fix("yesterday"),                                      # skipped: unreadable
        fix(1733800000000),                                    # skipped: not a time
        fix(None),                                             # skipped: no time
        {"lat": 21.0, "lon": 85.7},                            # skipped: no time
    ]
    out = dvc.record_locations(db, dev_id, batch)
    check("the good ones stored and the bad ones skipped, in one batch",
          (out["stored"], out["skipped"], out["duplicates"]), (5, 7, 0))
    check("the current position is the newest good fix, not a future one", last_at(), soon)
    naive_row = db.execute(text("""
        SELECT recorded_at FROM hoto_device_location
         WHERE device_id = :d ORDER BY abs(extract(epoch FROM recorded_at - :t)) LIMIT 1"""),
        {"d": dev_id, "t": now - timedelta(minutes=1)}).scalar()
    db.rollback()
    check("a time with no zone is read in the database's zone, as before",
          naive_row, now - timedelta(minutes=1))
    wild = db.execute(text("""
        SELECT accuracy_m, speed_mps, heading, battery_pct FROM hoto_device_location
         WHERE device_id = :d AND accuracy_m IS NULL"""), {"d": dev_id}).mappings().first()
    db.rollback()
    check("out-of-range extras are dropped, the fix kept",
          dict(wild) if wild else None,
          {"accuracy_m": None, "speed_mps": None, "heading": None, "battery_pct": None})

    print("sent again, nothing doubles")
    again = dvc.record_locations(db, dev_id, batch)
    check("all duplicates or skipped", (again["stored"], again["skipped"], again["duplicates"]),
          (0, 7, 5))

    print("a position already frozen in the future is freed by the next good fix")
    db.execute(text("UPDATE hoto_device SET last_location_at = now() + interval '1 year' "
                    "WHERE device_id = :d"), {"d": dev_id})
    db.commit()
    dvc.record_locations(db, dev_id, [fix(iso(now))])
    check("the current position is now again", last_at(), now)
    dvc.record_locations(db, dev_id, [fix(iso(now - timedelta(hours=1)))])
    check("and an older fix still does not move it back", last_at(), now)

    print("through the endpoint the app calls")
    app = FastAPI()
    app.include_router(router_mod.router)
    web = TestClient(app, raise_server_exceptions=False)
    r = web.post("/api/hoto/device/locations", headers={"X-HOTO-Device": token},
                 json={"fixes": [fix("not a time"), fix(iso(now - timedelta(seconds=30)))]})
    check("a batch with an unreadable time is a 200, not a 500",
          (r.status_code, r.json().get("stored"), r.json().get("skipped")), (200, 1, 1))
finally:
    db.rollback()
    db.execute(text("DELETE FROM hoto_device WHERE device_code = :c"), {"c": CODE})
    db.commit()

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
