"""The old shift-log form's history into the Daily Shift Report's tables.

WHY. Until 9 December 2026 the mine entered each shift in the old IMOS form,
stored in MySQL balcorpdb.mines_tipper_details. From 10 December it enters
the Daily Shift Report (minehub.dsr_*). OEE and LCM are to read one source,
so the old history is copied across, in the Daily Shift Report's own shape:

    one old row  ->  dsr_unit_shift  (meters, location, type of work, remark,
                                      party where it differs from the unit's,
                                      the run / deviation hours as entered)
                     dsr_material    (one row per trip column with trips > 0)
                     dsr_loss        (one row per loss head with hours > 0)
    one shift    ->  dsr_report      (shift hours from the shift calendar, the
                                      incharge named most often in that shift)

WHAT IT NEVER TOUCHES. A (date, shift) already in dsr_report is skipped whole
— what somebody entered in the new form wins. MySQL is only read.

WHICH ROWS. 1 July 2026 - 9 December 2026 by default. Before July the old form
wrote several machines into one row ("470-7,MAN-67,80,..."), which cannot be
split into units without guessing, so those rows are left where they are.

WHICH UNIT. An old equipment_name is matched, spaces and case ignored, to
  1. NAME_MAP below — names proved by evidence (meters that run on from the
     old form's last CMR on 9 Dec to the new form's first OMR on 10 Dec, or
     the registration in the name), then
  2. dsr_unit.name_shift_log, then
  3. dsr_unit.name.
A name that still matches nothing is created as a RETIRED unit (is_active =
FALSE), so its history is kept and today's sheet shows nothing new.

SEVERAL OLD ROWS FOR ONE UNIT IN ONE SHIFT (169 cases) are merged: trips,
losses and the entered hours are added (that is what every dashboard did with
them), OMR is the lowest, CMR the highest, text fields joined.

EVERYTHING IT WRITES carries updated_by = ACTOR, so it can be found — and
removed — by that one value:

    DELETE FROM minehub.dsr_loss       WHERE updated_by = 'backfill-tipper-details';
    DELETE FROM minehub.dsr_material   WHERE updated_by = 'backfill-tipper-details';
    DELETE FROM minehub.dsr_unit_shift WHERE updated_by = 'backfill-tipper-details';
    DELETE FROM minehub.dsr_report     WHERE updated_by = 'backfill-tipper-details';
    DELETE FROM minehub.dsr_unit       WHERE updated_by = 'backfill-tipper-details';

entry_id / entry_date keep who entered the row in the old form, and when.
Needs migration 196 (entered_run_hours / entered_deviation_hours).

Usage:
    python minehub/backfill_dsr_from_tipper_details.py            # dry run: report only
    python minehub/backfill_dsr_from_tipper_details.py --verify   # write in a transaction, reconcile, roll back
    python minehub/backfill_dsr_from_tipper_details.py --apply    # write, reconcile, commit
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from sqlalchemy import text                       # noqa: E402

import app.minehub_db as mh                       # noqa: E402
from app.database import engine as mysql_engine   # noqa: E402

ACTOR = "backfill-tipper-details"
SRC = "mines_tipper_details"
FROM_DEFAULT = date(2026, 7, 1)
TO_DEFAULT = date(2026, 12, 9)

# Old name -> dsr_unit.name, where the old name is not the unit's name_shift_log.
# The evidence for each is the reason it is here; a name is never guessed.
NAME_MAP = {
    # meters: old CMR on 9 Dec C == new OMR on 10 Dec A
    "TATA-490":      "Long Boom (Zaxis 490)",        # 4997.5
    "DOZCO-D424C3":  "Dozco Dozer",                  # 739.2
    "BD-80 DOZER":   "BD-80-15306",                  # 8514.8
    "TATA-350(2)":   "TATA HITACHI-350-2",           # 2956.3
    "DRILL-1":       "Atlas Copco Drill ICM 260-3",  # 144.3 (unit 'Atlas Copco Drill ICM 260' opened at 0)
    # the same machine by its name
    "CAT DOZER":     "CAT DOZER D6R",
    # dumpers: registration / fleet number in the name
    "TATA HYVA(OD 02 DS 0957)": "TATA PRIMA 0957",
    "TATA HYVA(OD 02 DS 0904)": "TATA PRIMA 0904",
    "TATA HYVA(OD 02 DS 0976)": "TATA PRIMA 0976",
    "TATA HYVA(OD 35 J 8973)":  "OD 35 J 8973",
    "TATA HYVA(OD 02 CZ 6336)": "OD 02 CZ 6336",
    **{f"PRIMA-{n}35": f"TATA PRIMA-{n}" for n in range(51, 61)},
}
# Old names with no unit in the Daily Shift Report: created retired.
#   TATA-350  — the single name used before the split into 350(1)/(2) on
#               3 Oct; it was sometimes more than one machine, so it is kept
#               apart rather than given to either successor.
NEW_UNITS = {
    "TATA-350": ("EQUIPMENT", "DASHMESH"),
    "MAN-48":   ("DUMPER", "BAL"),
    "MAN-73":   ("DUMPER", "BAL"),
}
DUMPER_PREFIXES = ("MAN-", "PRIMA-", "TATA HYVA")

NUM = re.compile(r"^-?\d*\.?\d+$|^-?\d+\.$")


def key(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).upper()


def num(v, problems: list, where: str) -> Decimal | None:
    s = (str(v).strip() if v is not None else "")
    if s == "":
        return None
    if not NUM.match(s):
        problems.append(f"{where}: '{s}' is not a number - left out")
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        problems.append(f"{where}: '{s}' is not a number - left out")
        return None


def join(vals) -> str | None:
    out = []
    for v in vals:
        v = (v or "").strip()
        if v and v.lower() not in (x.lower() for x in out):
            out.append(v)
    return "; ".join(out) or None


def load(lo: date, hi: date):
    with mysql_engine.connect() as c:
        cols = [r[0] for r in c.execute(text(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t ORDER BY ORDINAL_POSITION"), {"t": SRC})]
        locs = {r[0]: r[1] for r in c.execute(text("SELECT Loc_Id, Loc_Desc FROM mines_location_master"))} \
            if "Loc_Id" in cols else {}
        rows = [dict(r._mapping) for r in c.execute(text(
            f"SELECT * FROM {SRC} WHERE Prod_date BETWEEN :lo AND :hi ORDER BY Prod_date, Shift, Entry_Row_Id"),
            {"lo": lo, "hi": hi})]
    return cols, locs, rows


def build(pg, lo: date, hi: date):
    """Read both sides and work out every row to write. Writes nothing."""
    from app.services import daily_shift_report as dsr
    cols, locs, rows = load(lo, hi)
    lower = {c.lower(): c for c in cols}
    units = [dict(r._mapping) for r in pg.execute(text(
        "SELECT unit_id, section, party, name, name_shift_log FROM minehub.dsr_unit"))]
    by_name = {key(u["name"]): u for u in units}
    by_log = {key(u["name_shift_log"]): u for u in units if u["name_shift_log"]}
    mat_cols = [dict(r._mapping) for r in pg.execute(text(
        "SELECT column_code, shift_log_column, for_equipment, for_dumper FROM minehub.dsr_material_column "
        "WHERE shift_log_column IS NOT NULL"))]
    loss_codes = [r[0] for r in pg.execute(text("SELECT column_code FROM minehub.dsr_loss_column"))]
    dsr_locs = {key(r[0]): r[0] for r in pg.execute(text("SELECT name FROM minehub.dsr_location"))}
    filed = {(r[0], r[1]) for r in pg.execute(text(
        "SELECT report_date, shift_code FROM minehub.dsr_report WHERE report_date BETWEEN :lo AND :hi"),
        {"lo": lo, "hi": hi})}

    problems: list[str] = []
    new_units: dict[str, dict] = {}
    unmatched = Counter()

    def unit_for(name: str):
        k = key(name)
        if k in {key(x) for x in NAME_MAP}:
            target = next(v for x, v in NAME_MAP.items() if key(x) == k)
            u = by_name.get(key(target))
            if not u:
                raise SystemExit(f"NAME_MAP names a unit that does not exist: {target}")
            return u
        if k in by_log:
            return by_log[k]
        if k in by_name:
            return by_name[k]
        nk = next((x for x in NEW_UNITS if key(x) == k), None)
        sec, party = NEW_UNITS[nk] if nk else (
            ("DUMPER" if k.startswith(DUMPER_PREFIXES) else "EQUIPMENT"), None)
        if not nk:
            unmatched[name.strip()] += 1
        return new_units.setdefault(k, {"unit_id": None, "section": sec, "party": party,
                                        "name": name.strip(), "name_shift_log": name.strip(), "_new": True})

    shifts_of: dict[date, dict] = {}
    groups: dict[tuple, list] = defaultdict(list)
    skipped_filed = Counter()
    for r in rows:
        d, s = r[lower["prod_date"]], (r[lower["shift"]] or "").strip().upper()
        if (d, s) in filed:
            skipped_filed[(d, s)] += 1
            continue
        if not (r[lower["equipment_name"]] or "").strip():
            problems.append(f"row {r[lower['entry_row_id']]}: no equipment name - left out")
            continue
        u = unit_for(r[lower["equipment_name"]])
        groups[(d, s, key(u["name"]))].append((u, r))
        if d not in shifts_of:
            shifts_of[d] = {x["code"]: x for x in dsr.shifts(pg, d)}

    out_units, out_mat, out_loss, reports = [], [], [], {}
    for (d, s, _), items in sorted(groups.items(), key=lambda x: (x[0][0], x[0][1], x[0][2])):
        u = items[0][0]
        if s not in shifts_of[d]:
            problems.append(f"{d} shift {s}: not in the shift calendar - {len(items)} row(s) left out")
            continue
        where = f"{d} {s} {u['name']}"
        omrs, cmrs, run, dev = [], [], Decimal(0), Decimal(0)
        has_run = has_dev = False
        mats, losses = defaultdict(Decimal), defaultdict(Decimal)
        for _, r in items:
            o, c = num(r[lower["omr"]], problems, where + " OMR"), num(r[lower["cmr"]], problems, where + " CMR")
            if o is not None:
                omrs.append(o)
            if c is not None:
                cmrs.append(c)
            x = num(r[lower["running_hours"]], problems, where + " run")
            if x is not None:
                run += x; has_run = True
            x = num(r[lower["deviation_hours"]], problems, where + " deviation")
            if x is not None:
                dev += x; has_dev = True
            for m in mat_cols:
                if not m["for_" + u["section"].lower()] or m["shift_log_column"].lower() not in lower:
                    continue
                x = num(r[lower[m["shift_log_column"].lower()]], problems, f"{where} {m['shift_log_column']}")
                if x:
                    mats[m["column_code"]] += x
            for code in loss_codes:
                if code.lower() in lower:
                    x = num(r[lower[code.lower()]], problems, f"{where} {code}")
                    if x:
                        losses[code] += x
        omr = min(omrs) if omrs else None
        cmr = max(cmrs) if cmrs else None
        if omr is not None and omr < 0:
            problems.append(f"{where}: OMR {omr} below zero - left out"); omr = None
        if omr is not None and cmr is not None and cmr < omr:
            problems.append(f"{where}: CMR {cmr} below OMR {omr} - CMR left out"); cmr = None
        if has_run and run < 0:
            problems.append(f"{where}: run {run} below zero - left out"); has_run = False
        if has_dev and dev < 0:
            problems.append(f"{where}: deviation {dev} below zero - left out"); has_dev = False
        loc_names = []
        for _, r in items:
            n = locs.get(r.get(lower.get("loc_id", ""), None))
            if n:
                loc_names.append(dsr_locs.get(key(n), n.strip()))
        parties = {(r[lower["party_name"]] or "").strip() for _, r in items} - {""}
        party = join(p for p in parties if key(p) != key(u["party"]))
        first = items[0][1]
        out_units.append({
            "d": d, "s": s, "u": u, "party": (party or None) and party[:60],
            "omr": omr, "cmr": cmr,
            "loc": (join(loc_names) or None) and join(loc_names)[:120],
            "work": (join(r[lower["type_work"]] for _, r in items) or None) and join(r[lower["type_work"]] for _, r in items)[:200],
            "remark": join(r[lower["remark"]] for _, r in items),
            "run": run if has_run else None, "dev": dev if has_dev else None,
            "eid": str(first[lower["entry_id"]] or ACTOR)[:50], "edate": first[lower["entry_date"]],
        })
        for code, q in mats.items():
            if q < 0 or q > 9999:
                problems.append(f"{where} {code}: {q} trips is out of range - left out")
            else:
                out_mat.append((d, s, u, code, q))
        for code, h in losses.items():
            if h < 0 or h > 24:
                problems.append(f"{where} {code}: {h} h is out of range - left out")
            else:
                out_loss.append((d, s, u, code, h))
        rep = reports.setdefault((d, s), {"inch": Counter(), "eid": Counter(), "edate": None,
                                          "hours": shifts_of[d][s]["hours"]})
        for _, r in items:
            if (r[lower["shift_incharge"]] or "").strip():
                rep["inch"][re.sub(r"\s+", " ", r[lower["shift_incharge"]].strip())] += 1
            if r[lower["entry_id"]]:
                rep["eid"][str(r[lower["entry_id"]])] += 1
            ed = r[lower["entry_date"]]
            if ed and (rep["edate"] is None or ed < rep["edate"]):
                rep["edate"] = ed
    return {"rows": rows, "groups": groups, "units": out_units, "mat": out_mat, "loss": out_loss,
            "reports": reports, "new_units": new_units, "unmatched": unmatched,
            "problems": problems, "skipped_filed": skipped_filed}


def write(pg, plan) -> None:
    def ts(dv):
        return datetime(dv.year, dv.month, dv.day) if isinstance(dv, date) and not isinstance(dv, datetime) else dv
    for u in plan["new_units"].values():
        u["unit_id"] = pg.execute(text("""
            INSERT INTO minehub.dsr_unit (section, party, name, name_shift_log, sort_order, is_active, entry_id, updated_by)
            VALUES (CAST(:sec AS varchar), :party, :name, :log,
                    (SELECT coalesce(max(sort_order), 0) + 10 FROM minehub.dsr_unit WHERE section = CAST(:sec AS varchar)),
                    FALSE, :a, :a) RETURNING unit_id"""),
            {"sec": u["section"], "party": u["party"], "name": u["name"], "log": u["name_shift_log"], "a": ACTOR}).scalar()
    for (d, s), r in sorted(plan["reports"].items()):
        pg.execute(text("""
            INSERT INTO minehub.dsr_report (report_date, shift_code, shift_hours, shift_incharge, remarks,
                                            entry_id, entry_date, updated_by)
            VALUES (:d, :s, :h, :i, NULL, :e, coalesce(:ed, now()), :a)"""),
            {"d": d, "s": s, "h": r["hours"], "i": (r["inch"].most_common(1)[0][0][:120] if r["inch"] else None),
             "e": (r["eid"].most_common(1)[0][0] if r["eid"] else ACTOR)[:50], "ed": ts(r["edate"]), "a": ACTOR})
    pg.execute(text("""
        INSERT INTO minehub.dsr_unit_shift (report_date, shift_code, unit_id, party, omr, cmr, location, work_type,
                                            remark, entered_run_hours, entered_deviation_hours,
                                            entry_id, entry_date, updated_by)
        VALUES (:d, :s, :u, :party, :omr, :cmr, :loc, :work, :remark, :run, :dev, :eid, coalesce(:edate, now()), :a)"""),
        [{"d": x["d"], "s": x["s"], "u": x["u"]["unit_id"], "party": x["party"], "omr": x["omr"], "cmr": x["cmr"],
          "loc": x["loc"], "work": x["work"], "remark": x["remark"], "run": x["run"], "dev": x["dev"],
          "eid": x["eid"], "edate": ts(x["edate"]), "a": ACTOR} for x in plan["units"]])
    eid = {(x["d"], x["s"], x["u"]["unit_id"]): (x["eid"], ts(x["edate"])) for x in plan["units"]}
    for table, col, rows in (("dsr_material", "qty", plan["mat"]), ("dsr_loss", "hours", plan["loss"])):
        if rows:
            pg.execute(text(f"""
                INSERT INTO minehub.{table} (report_date, shift_code, unit_id, column_code, {col},
                                             entry_id, entry_date, updated_by)
                VALUES (:d, :s, :u, :c, :v, :eid, coalesce(:edate, now()), :a)"""),
                [{"d": d, "s": s, "u": u["unit_id"], "c": c, "v": v,
                  "eid": eid[(d, s, u["unit_id"])][0], "edate": eid[(d, s, u["unit_id"])][1], "a": ACTOR}
                 for d, s, u, c, v in rows])


def reconcile(pg, plan, lo: date, hi: date) -> bool:
    """Per month: every figure written, summed in Postgres, against the same
    figure summed from the MySQL rows that were taken. Exact match or fail."""
    want = defaultdict(Decimal)
    for x in plan["units"]:
        m = x["d"].strftime("%Y-%m")
        want[(m, "rows")] += 1
        if x["run"] is not None:
            want[(m, "run")] += x["run"]
        if x["dev"] is not None:
            want[(m, "dev")] += x["dev"]
    for d, s, u, c, v in plan["mat"]:
        want[(d.strftime("%Y-%m"), "mat:" + c)] += v
    for d, s, u, c, v in plan["loss"]:
        want[(d.strftime("%Y-%m"), "loss:" + c)] += v
    got = defaultdict(Decimal)
    p = {"a": ACTOR, "lo": lo, "hi": hi}
    for m, n, run, dev in pg.execute(text("""
            SELECT to_char(report_date, 'YYYY-MM'), count(*), sum(entered_run_hours), sum(entered_deviation_hours)
              FROM minehub.dsr_unit_shift WHERE updated_by = :a AND report_date BETWEEN :lo AND :hi GROUP BY 1"""), p):
        got[(m, "rows")] += n
        if run is not None:
            got[(m, "run")] += run
        if dev is not None:
            got[(m, "dev")] += dev
    for table, col, tag in (("dsr_material", "qty", "mat:"), ("dsr_loss", "hours", "loss:")):
        for m, c, v in pg.execute(text(f"""
                SELECT to_char(report_date, 'YYYY-MM'), column_code, sum({col}) FROM minehub.{table}
                 WHERE updated_by = :a AND report_date BETWEEN :lo AND :hi GROUP BY 1, 2"""), p):
            got[(m, tag + c)] += v
    bad = [(k, want[k], got[k]) for k in sorted(set(want) | set(got)) if want[k] != got[k]]
    # And the source itself: the same sums straight from MySQL, for the rows taken.
    src = defaultdict(Decimal)
    probs: list = []
    lower_cols = None
    for (d, s, _), items in plan["groups"].items():
        for u, r in items:
            if lower_cols is None:
                lower_cols = {c.lower(): c for c in r}
            m = d.strftime("%Y-%m")
            for code in {c for _, _, _, c, _ in plan["loss"]}:
                v = num(r.get(lower_cols.get(code.lower(), "")), probs, "")
                if v and v > 0:
                    src[(m, "loss:" + code)] += v
    loss_bad = [(k, src[k], got[k]) for k in sorted(src) if src[k] != got[k]]
    print(f"\n  reconcile: {len(want)} monthly figures compared, {len(bad)} differ (plan vs written)")
    for k, w, g in bad[:20]:
        print(f"    {k}: planned {w}  written {g}")
    print(f"  reconcile: {len(src)} monthly loss figures from MySQL, {len(loss_bad)} differ from what was written"
          " (a difference here is only a value the problems list says was left out)")
    for k, w, g in loss_bad[:20]:
        print(f"    {k}: mysql {w}  written {g}")
    return not bad


def cross_check(pg, lo: date, hi: date) -> bool:
    """Independent of the plan: per month, sums taken by SQL straight from MySQL
    (every row of the period) against sums of what this run wrote in Postgres.
    Trips by old column, run and deviation hours, and every loss head."""
    n = r"TRIM(%s) REGEXP '^-?[0-9]*[.]?[0-9]+[.]?$'"
    v = lambda c: f"SUM(CASE WHEN {n % c} AND CAST(TRIM({c}) AS DECIMAL(14,2)) > 0 THEN CAST(TRIM({c}) AS DECIMAL(14,2)) ELSE 0 END)"
    mats = [r[0] for r in pg.execute(text(
        "SELECT DISTINCT lower(shift_log_column) FROM minehub.dsr_material_column WHERE shift_log_column IS NOT NULL"))]
    losses = [r[0] for r in pg.execute(text("SELECT column_code FROM minehub.dsr_loss_column"))]
    with mysql_engine.connect() as c:
        filed = {(r[0], r[1]) for r in pg.execute(text(
            "SELECT report_date, shift_code FROM minehub.dsr_report WHERE report_date BETWEEN :lo AND :hi "
            "AND updated_by IS DISTINCT FROM :a"), {"lo": lo, "hi": hi, "a": ACTOR})}
        if filed:
            print(f"  cross-check: {len(filed)} shifts already in the new form are outside this comparison")
        sel = ", ".join([v(m) for m in mats] + [v("running_hours"), v("deviation_hours")] + [v(x) for x in losses])
        my = {}
        for r in c.execute(text(f"SELECT DATE_FORMAT(Prod_date, '%Y-%m'), {sel} FROM {SRC} "
                                "WHERE Prod_date BETWEEN :lo AND :hi AND TRIM(COALESCE(equipment_name, '')) <> '' "
                                "GROUP BY 1"), {"lo": lo, "hi": hi}):
            vals = list(r[1:])
            for i, m in enumerate(mats):
                my[(r[0], "trips:" + m)] = vals[i]
            my[(r[0], "run")] = vals[len(mats)]
            my[(r[0], "dev")] = vals[len(mats) + 1]
            for i, x in enumerate(losses):
                my[(r[0], "loss:" + x)] = vals[len(mats) + 2 + i]
    p = {"a": ACTOR, "lo": lo, "hi": hi}
    got = defaultdict(Decimal)
    for m, col, q in pg.execute(text("""
            SELECT to_char(x.report_date, 'YYYY-MM'), lower(c.shift_log_column), sum(x.qty)
              FROM minehub.dsr_material x JOIN minehub.dsr_material_column c USING (column_code)
             WHERE x.updated_by = :a AND x.report_date BETWEEN :lo AND :hi GROUP BY 1, 2"""), p):
        got[(m, "trips:" + col)] += q
    for m, run, dev in pg.execute(text("""
            SELECT to_char(report_date, 'YYYY-MM'), coalesce(sum(entered_run_hours), 0), coalesce(sum(entered_deviation_hours), 0)
              FROM minehub.dsr_unit_shift WHERE updated_by = :a AND report_date BETWEEN :lo AND :hi GROUP BY 1"""), p):
        got[(m, "run")] += run
        got[(m, "dev")] += dev
    for m, code, h in pg.execute(text("""
            SELECT to_char(report_date, 'YYYY-MM'), column_code, sum(hours) FROM minehub.dsr_loss
             WHERE updated_by = :a AND report_date BETWEEN :lo AND :hi GROUP BY 1, 2"""), p):
        got[(m, "loss:" + code)] += h
    keys = sorted(set(my) | set(got))
    diff = [(k, Decimal(my.get(k) or 0), got.get(k, Decimal(0))) for k in keys
            if Decimal(my.get(k) or 0) != got.get(k, Decimal(0))]
    print(f"  cross-check (SQL on MySQL vs Postgres): {len(keys)} monthly figures, {len(diff)} differ")
    for k, a_, b_ in diff[:30]:
        print(f"    {k}: mysql {a_}  postgres {b_}  (diff {b_ - a_})")
    return not diff


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true", help="write, reconcile, commit")
    g.add_argument("--verify", action="store_true", help="write in a transaction, reconcile, roll back")
    ap.add_argument("--from", dest="lo", type=date.fromisoformat, default=FROM_DEFAULT)
    ap.add_argument("--to", dest="hi", type=date.fromisoformat, default=TO_DEFAULT)
    a = ap.parse_args()

    pg = mh.SessionLocal()
    try:
        print(f"  database  : {mh.engine.url.host} / {mh.engine.url.database}")
        need = pg.execute(text("""SELECT count(*) FROM information_schema.columns WHERE table_schema = 'minehub'
                                   AND table_name = 'dsr_unit_shift'
                                   AND column_name IN ('entered_run_hours', 'entered_deviation_hours')""")).scalar()
        if need != 2:
            if a.apply:
                raise SystemExit("Migration 196 is not applied here: dsr_unit_shift has no entered_run_hours.")
            if a.verify:
                # A rehearsal: 196 runs inside this same transaction and is rolled back with it.
                print("  migration 196 not applied here - running it inside the rehearsal transaction")
                mig = Path(__file__).resolve().parent / "migrations" / "196_dsr_hours_as_entered_in_the_old_form.sql"
                pg.execute(text(mig.read_text(encoding="utf-8")))
                assert pg.execute(text("""SELECT count(*) FROM information_schema.columns WHERE table_schema = 'minehub'
                                   AND table_name = 'dsr_unit_shift' AND column_name = 'entered_run_hours'""")).scalar() == 1
        done = pg.execute(text("SELECT count(*) FROM minehub.dsr_unit_shift WHERE updated_by = :a"), {"a": ACTOR}).scalar()
        if done and (a.apply or a.verify):
            raise SystemExit(f"{done} rows from an earlier backfill are already here - remove them first (see the docstring).")
        plan = build(pg, a.lo, a.hi)
        print(f"  period    : {a.lo} .. {a.hi}")
        print(f"  old rows  : {len(plan['rows'])} read, "
              f"{sum(plan['skipped_filed'].values())} skipped (shift already in the new form: "
              f"{sorted({f'{d} {s}' for d, s in plan['skipped_filed']}) or 'none'})")
        merged = sum(1 for v in plan["groups"].values() if len(v) > 1)
        print(f"  to write  : {len(plan['reports'])} shifts, {len(plan['units'])} unit-shifts "
              f"({merged} merged from several old rows), {len(plan['mat'])} trip figures, {len(plan['loss'])} loss figures")
        print(f"  new units : {[(u['name'], u['section']) for u in plan['new_units'].values()] or 'none'} (created retired)")
        if plan["unmatched"]:
            print(f"  NOT MAPPED: {dict(plan['unmatched'])}")
        print(f"  problems  : {len(plan['problems'])}")
        for p in plan["problems"][:40]:
            print("    -", p)
        if len(plan["problems"]) > 40:
            print(f"    ... and {len(plan['problems']) - 40} more")
        by_unit = Counter(x["u"]["name"] for x in plan["units"])
        print("  per unit  :", ", ".join(f"{n} {c}" for n, c in sorted(by_unit.items())))
        if not (a.apply or a.verify):
            print("\n  dry run - nothing written.")
            return
        pg.execute(text("SET LOCAL lock_timeout = '5s'"))
        write(pg, plan)
        ok = reconcile(pg, plan, a.lo, a.hi)
        ok = cross_check(pg, a.lo, a.hi) and ok
        if a.apply and ok:
            pg.commit()
            print("\n  committed.")
        else:
            pg.rollback()
            print("\n  rolled back." + ("" if ok else " RECONCILIATION FAILED."))
    finally:
        pg.close()


if __name__ == "__main__":
    main()
