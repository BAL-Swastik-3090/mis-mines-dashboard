"""A handover is checked against the checklist the tablet showed.

── WHY THIS FILE EXISTS ──────────────────────────────────────────────────────
On the day a new checklist version is published, a tablet that has not synced
since still shows the previous one. Its handover answers that one's checks.
submit() used to check the answers against the version in force instead, find
every one of its checks "unanswered", and refuse the handover for good --
though it happened exactly as recorded. Migration 170 (one sheet for every
vehicle) would have done that to every Dozer, Excavator and Tipper handover
filed on a stale tablet on the day it went live.

This files three handovers on a machine type with two ACTIVE versions:
  1. answered on the OLDER version, and naming it -- accepted, stored as
     answered, the mismatch raised for the office;
  2. answered on the current version -- accepted, no mismatch;
  3. answered on the older version but naming a template of ANOTHER machine
     type -- falls back to the version in force, so it is refused as
     unanswered, as before.

Needs an asset type with two ACTIVE templates (dev has three since 170); skips
otherwise. Filed against January 2025 and removed afterwards.

Run: python tests/test_hoto_template_shown.py
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text                                   # noqa: E402
from app.minehub_db import get_minehub_db                     # noqa: E402
from app.services import hoto_capture as cap                  # noqa: E402
from app.services.hoto_masters import resolve_template        # noqa: E402

ok = True


def check(name, got, want):
    global ok
    good = got == want
    ok = ok and good
    print(f"  {'PASS' if good else 'FAIL'}  {name}")
    if not good:
        print(f"        got {got!r}, wanted {want!r}")


db = next(get_minehub_db())
pair = db.execute(text("""
    SELECT t.asset_type_id, min(t.template_id) AS old_tpl
      FROM hoto_checklist_template t
     WHERE t.status = 'ACTIVE' AND t.plant_id IS NULL AND t.org_unit_id IS NULL
       AND EXISTS (SELECT 1 FROM asset a WHERE a.asset_type_id = t.asset_type_id)
     GROUP BY t.asset_type_id HAVING count(*) > 1
     ORDER BY t.asset_type_id LIMIT 1""")).mappings().first()
if not pair:
    print("SKIP: no machine type has two ACTIVE checklists here")
    sys.exit(0)

asset = db.execute(text("""
    SELECT asset_id FROM asset WHERE asset_type_id = :t ORDER BY asset_id LIMIT 1"""),
    {"t": pair["asset_type_id"]}).scalar()
current = resolve_template(db, pair["asset_type_id"])
old = db.execute(text("SELECT template_id, version FROM hoto_checklist_template WHERE template_id = :t"),
                 {"t": pair["old_tpl"]}).mappings().first()
other_type_tpl = db.execute(text("""
    SELECT template_id FROM hoto_checklist_template
     WHERE asset_type_id <> :t AND status = 'ACTIVE' ORDER BY template_id LIMIT 1"""),
    {"t": pair["asset_type_id"]}).scalar()
assert current["template_id"] != old["template_id"], "the resolver should pick the newer one"


def answers_for(template_id):
    rows = db.execute(text("""
        SELECT i.item_id, i.response_type, i.min_value, i.max_value, i.adverse_answer
          FROM hoto_checklist_item i
          JOIN hoto_checklist_section s ON s.section_id = i.section_id
         WHERE s.template_id = :t AND i.status = 'ACTIVE'"""), {"t": template_id}).mappings().all()
    out = []
    for i in rows:
        rt = i["response_type"]
        if rt == "NUMERIC":
            lo, hi = i["min_value"], i["max_value"]
            out.append({"item_id": i["item_id"],
                        "numeric_value": (float(lo) + float(hi)) / 2 if lo is not None and hi is not None else 1})
        elif rt == "YES_NO":
            out.append({"item_id": i["item_id"],
                        "answer": "NO" if (i["adverse_answer"] or "YES") == "YES" else "YES"})
        elif rt == "LEVEL":
            out.append({"item_id": i["item_id"], "answer": "NORMAL"})
        else:
            out.append({"item_id": i["item_id"], "answer": "OK"})
    return out


filed: list[int] = []


def file(at, template_id, template_version, answered_on):
    r = cap.submit(db, {
        "client_uuid": str(uuid.uuid4()), "asset_id": asset, "session_type": "MID_SHIFT",
        "captured_at": at, "meter_reading": 100, "status": "SUBMITTED",
        "template_id": template_id, "template_version": template_version,
        "responses": answers_for(answered_on)}, "test")
    filed.append(r["session_id"])
    return r


def stored(session_id):
    return db.execute(text("SELECT template_id FROM hoto_session WHERE session_id = :s"),
                      {"s": session_id}).scalar()


def raised(session_id):
    return db.execute(text("""
        SELECT detail FROM ops_exception WHERE raised_by = 'test' AND detail LIKE :d"""),
        {"d": f"%template {old['template_id']} v{old['version']}%"}).scalar()


try:
    print(f"machine type {pair['asset_type_id']}: older template {old['template_id']} "
          f"v{old['version']}, in force {current['template_id']} v{current['version']}")

    print("\n1. a stale tablet, answering the older version")
    r = file("2025-01-22T08:00:00+05:30", old["template_id"], old["version"], old["template_id"])
    check("accepted", r.get("created"), True)
    check("stored as the checklist it answered", stored(r["session_id"]), old["template_id"])
    check("the server says the device drifted", r.get("template_drift"), True)
    d = raised(r["session_id"]) or ""
    check("the office is told it was checked against the one answered",
          "checked against the one it answered" in d, True)

    print("\n2. an up-to-date tablet")
    r = file("2025-01-22T09:00:00+05:30", current["template_id"], current["version"],
             current["template_id"])
    check("accepted", r.get("created"), True)
    check("stored as the version in force", stored(r["session_id"]), current["template_id"])
    check("no drift", r.get("template_drift"), False)

    print("\n3. naming a template from another machine type")
    try:
        file("2025-01-22T10:00:00+05:30", other_type_tpl, 1, old["template_id"])
        check("refused as unanswered against the version in force", "accepted", "refused")
    except cap.CaptureError as e:
        check("refused as unanswered against the version in force",
              all(p.startswith("unanswered") for p in e.problems), True)
        db.rollback()
finally:
    if filed:
        db.rollback()
        db.execute(text("DELETE FROM ops_exception WHERE raised_by = 'test'"))
        db.execute(text("DELETE FROM hoto_defect_sighting WHERE session_id = ANY(:s)"), {"s": filed})
        db.execute(text("DELETE FROM hoto_response WHERE session_id = ANY(:s)"), {"s": filed})
        db.execute(text("DELETE FROM hoto_session WHERE session_id = ANY(:s)"), {"s": filed})
        db.commit()
        print(f"\n  ({len(filed)} test handovers removed)")
    db.close()

print("\n" + ("ALL PASS" if ok else "FAILURES ABOVE"))
sys.exit(0 if ok else 1)
