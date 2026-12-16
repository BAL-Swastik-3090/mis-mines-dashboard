"""Daily Shift Report days copied back into the old shift-log table, so the
dashboards that still read MySQL show them.

WHY. Production's OEE / LCM / tipper OEE still read MySQL
balcorpdb.mines_tipper_details. From 10 December 2026 the mine enters the
Daily Shift Report (minehub.dsr_*) instead, so those screens stop at 9 Dec
until they are switched. This writes chosen days from the Daily Shift Report
into mines_tipper_details, one row per unit per shift, in the old form's own
format (varchar figures, empty = NULL, the old equipment names).

NOTHING IS DOUBLED. A unit already in mines_tipper_details for that date and
shift (by equipment name, case and spaces ignored) is skipped and reported;
its existing row is left exactly as it is. Nothing is updated or deleted.

THE NAMES. Each unit is written under the name the old form used for it — the
reverse of backfill_dsr_from_tipper_details.NAME_MAP, then the OEE fleet
master's shift-log name, then the unit's own name_shift_log, then its name —
because OEE, LCM and tipper OEE find machines by those names.

WHAT HAS NO OLD COLUMN is not written: the REHANDLING trip columns (the old
form never had them). Everything else maps one to one; running_hours is
CMR - OMR, deviation_hours is shift hours - run hours, total is the sum of
the seven trip columns (what tipper OEE reads as trips).

EVERY ROW IT INSERTS IS RECORDED in minehub/backups/ as a JSON file of
Entry_Row_Ids, so the copy can be found — and removed — exactly:

    DELETE FROM mines_tipper_details WHERE Entry_Row_Id IN (<ids from the file>);

Usage:
    python minehub/copy_dsr_to_tipper_details.py 2026-12-10 2026-12-12            # dry run
    python minehub/copy_dsr_to_tipper_details.py 2026-12-10 2026-12-12 --verify   # insert, check, roll back
    python minehub/copy_dsr_to_tipper_details.py 2026-12-10 2026-12-12 --apply    # insert, check, commit
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
sys.path.insert(0, str(HERE))

from sqlalchemy import text                       # noqa: E402

import app.minehub_db as mh                       # noqa: E402
from app.database import engine as mysql_engine   # noqa: E402
from backfill_dsr_from_tipper_details import NAME_MAP   # noqa: E402

SRC = "mines_tipper_details"


def key(s) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).upper()


def fmt(v, dp: int | None = None) -> str | None:
    """As the old form stored figures: plain text, no trailing zeros unless dp."""
    if v is None:
        return None
    d = Decimal(v)
    if dp is not None:
        return f"{d:.{dp}f}"
    s = format(d.normalize(), "f")
    return s


def old_names(pg) -> dict[int, str]:
    units = [dict(r._mapping) for r in pg.execute(text("""
        SELECT u.unit_id, u.name, u.name_shift_log, m.name_shift_log AS oee_log
          FROM minehub.dsr_unit u LEFT JOIN minehub.oee_equip_master m ON m.id = u.oee_equip_id"""))]
    by_name = {key(u["name"]): u["unit_id"] for u in units}
    out: dict[int, str] = {}
    for old, unit in NAME_MAP.items():
        uid = by_name.get(key(unit))
        if uid is not None:
            out[uid] = old
    claimed = {key(v) for v in out.values()}
    for u in units:
        if u["unit_id"] in out:
            continue
        for cand in (u["oee_log"], u["name_shift_log"]):
            if cand and key(cand) not in claimed:
                out[u["unit_id"]] = cand.strip()
                break
        else:
            out[u["unit_id"]] = u["name"].strip()
    return out


def build(pg, my, lo: date, hi: date):
    names = old_names(pg)
    loc_ids = {key(r[1]): r[0] for r in my.execute(text("SELECT Loc_Id, Loc_Desc FROM mines_location_master"))}
    existing = defaultdict(set)
    for d, s, n in my.execute(text(f"SELECT Prod_date, Shift, equipment_name FROM {SRC} "
                                   "WHERE Prod_date BETWEEN :lo AND :hi"), {"lo": lo, "hi": hi}):
        existing[(d, (s or "").upper())].add(key(n))
    p = {"lo": lo, "hi": hi}
    rows = [dict(r._mapping) for r in pg.execute(text("""
        SELECT s.report_date, s.shift_code, s.unit_id, u.section, coalesce(s.party, u.party) AS party,
               s.omr, s.cmr, s.run_hours, s.location, s.work_type, s.remark, s.entry_id, s.entry_date,
               r.shift_hours, r.shift_incharge
          FROM minehub.dsr_unit_shift s
          JOIN minehub.dsr_report r USING (report_date, shift_code)
          JOIN minehub.dsr_unit u USING (unit_id)
         WHERE s.report_date BETWEEN :lo AND :hi
         ORDER BY s.report_date, s.shift_code, u.section DESC, u.sort_order"""), p)]
    trips = defaultdict(dict)
    for r in pg.execute(text("""
            SELECT x.report_date, x.shift_code, x.unit_id, lower(c.shift_log_column) AS col, sum(x.qty) AS q
              FROM minehub.dsr_material x JOIN minehub.dsr_material_column c USING (column_code)
             WHERE c.shift_log_column IS NOT NULL AND x.report_date BETWEEN :lo AND :hi GROUP BY 1, 2, 3, 4"""), p):
        trips[(r.report_date, r.shift_code, r.unit_id)][r.col] = r.q
    left_out = list(pg.execute(text("""
            SELECT x.column_code, sum(x.qty) FROM minehub.dsr_material x JOIN minehub.dsr_material_column c USING (column_code)
             WHERE c.shift_log_column IS NULL AND x.report_date BETWEEN :lo AND :hi GROUP BY 1"""), p))
    loss = defaultdict(dict)
    for r in pg.execute(text("""SELECT report_date, shift_code, unit_id, column_code, hours FROM minehub.dsr_loss
                                 WHERE report_date BETWEEN :lo AND :hi"""), p):
        loss[(r.report_date, r.shift_code, r.unit_id)][r.column_code] = r.hours
    my_cols = {c.lower(): c for c in (r[0] for r in my.execute(text(
        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"),
        {"t": SRC}))}
    trip_cols = ["ore_quantity", "lg_quantity", "ob_quantity", "silt_quantity", "boulder", "tailing", "feed_to_cobp"]

    out, skipped, problems = [], [], []
    for r in rows:
        k = (r["report_date"], r["shift_code"], r["unit_id"])
        name = names[r["unit_id"]]
        if key(name) in existing[(r["report_date"], r["shift_code"].upper())]:
            skipped.append(f"{r['report_date']} {r['shift_code']} {name}")
            continue
        t, l = trips.get(k, {}), loss.get(k, {})
        run = r["run_hours"]
        dev = (Decimal(r["shift_hours"]) - run) if run is not None else None
        row = {
            "Prod_date": r["report_date"], "Shift": r["shift_code"][:1],
            "Loc_Id": loc_ids.get(key(r["location"])) if r["location"] else None,
            "type_work": (r["work_type"] or None) and r["work_type"][:50],
            "party_name": (r["party"] if r["section"] == "EQUIPMENT" else None),
            "shift_incharge": (re.sub(r"\s*\([^()]*\)\s*$", "", r["shift_incharge"]).strip()[:100]
                               if r["shift_incharge"] else None),
            "equipment_name": name[:100],
            "omr": fmt(r["omr"], 1) if r["omr"] is not None else None,
            "cmr": fmt(r["cmr"], 1) if r["cmr"] is not None else None,
            "running_hours": fmt(run, 1) if run is not None else None,
            "deviation_hours": fmt(dev, 2) if dev is not None else None,
            "total": fmt(sum((t.get(c, Decimal(0)) for c in trip_cols), Decimal(0)), 2),
            "remark": (r["remark"] or None) and r["remark"][:500],
            "Entry_Id": str(r["entry_id"] or "dsr")[:10],
            "Entry_Date": (r["entry_date"].date() if isinstance(r["entry_date"], datetime) else r["entry_date"]),
        }
        for c in trip_cols:
            row[c] = fmt(t[c]) if c in t else None
        for code, h in l.items():
            if code.lower() not in my_cols:
                problems.append(f"{r['report_date']} {r['shift_code']} {name}: loss head {code} has no MySQL column - left out")
                continue
            row[my_cols[code.lower()]] = fmt(h)
        if dev is not None and dev < 0:
            problems.append(f"{r['report_date']} {r['shift_code']} {name}: run {run} is longer than the shift")
        out.append(row)
    return out, skipped, problems, left_out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("lo", type=date.fromisoformat)
    ap.add_argument("hi", type=date.fromisoformat)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--verify", action="store_true")
    g.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    pg = mh.SessionLocal()
    with mysql_engine.connect() as my:
        print(f"  from      : postgres {mh.engine.url.host} / {mh.engine.url.database}")
        print(f"  into      : mysql {mysql_engine.url.host} / {mysql_engine.url.database}.{SRC}")
        rows, skipped, problems, left_out = build(pg, my, a.lo, a.hi)
        per = defaultdict(int)
        for r in rows:
            per[(str(r["Prod_date"]), r["Shift"])] += 1
        print(f"  to insert : {len(rows)} rows  {dict(sorted(per.items()))}")
        print(f"  skipped   : {len(skipped)} already in MySQL (left as they are)")
        for s in skipped:
            print("    -", s)
        print(f"  not copied (no old column): {[(c, float(q)) for c, q in left_out] or 'none'}")
        print(f"  problems  : {len(problems)}")
        for p in problems:
            print("    -", p)
        if not (a.verify or a.apply):
            print("\n  dry run - nothing written.")
            return
        my.rollback()                     # end the read-only transaction the reads opened
        tx = my.begin()
        my.execute(text("SET SESSION innodb_lock_wait_timeout = 5"))
        ids = []
        for r in rows:
            cols = list(r)
            res = my.execute(text(f"INSERT INTO {SRC} ({', '.join('`'+c+'`' for c in cols)}) "
                                  f"VALUES ({', '.join(':'+c for c in cols)})"), r)
            ids.append(res.lastrowid)
        # Check: what is now in MySQL for these ids, summed, against what was meant.
        want = defaultdict(Decimal)
        for r in rows:
            for c, v in r.items():
                if c not in ("Prod_date", "Shift", "Loc_Id", "Entry_Date") and isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v):
                    want[c] += Decimal(v)
        got = defaultdict(Decimal)
        num_cols = sorted(want)
        if ids:
            sel = ", ".join(f"SUM(CAST(NULLIF(`{c}`,'') AS DECIMAL(14,2)))" for c in num_cols)
            res = my.execute(text(f"SELECT COUNT(*), {sel} FROM {SRC} WHERE Entry_Row_Id IN :ids")
                             .bindparams(__import__('sqlalchemy').bindparam("ids", expanding=True)), {"ids": ids}).fetchone()
            n = res[0]
            for c, v in zip(num_cols, res[1:]):
                got[c] = v or Decimal(0)
        else:
            n = 0
        bad = [(c, want[c], got[c]) for c in num_cols if want[c] != got[c]]
        print(f"\n  check     : {n} rows read back (expected {len(rows)}), {len(num_cols)} column totals, {len(bad)} differ")
        for c, w, gg in bad:
            print(f"    {c}: meant {w}  stored {gg}")
        ok = n == len(rows) and not bad
        if a.apply and ok:
            tx.commit()
            f = HERE / "backups" / f"copy_dsr_to_tipper_details_{a.lo}_{a.hi}_{datetime.now():%Y%m%d_%H%M%S}.json"
            f.write_text(json.dumps({"table": SRC, "from": str(a.lo), "to": str(a.hi), "entry_row_ids": ids},
                                    indent=1), encoding="utf-8")
            print(f"  committed. {len(ids)} rows, Entry_Row_Id {min(ids) if ids else '-'}..{max(ids) if ids else '-'}")
            print(f"  ids saved : {f}")
        else:
            tx.rollback()
            print("  rolled back." + ("" if ok else " CHECK FAILED."))
    pg.close()


if __name__ == "__main__":
    main()
