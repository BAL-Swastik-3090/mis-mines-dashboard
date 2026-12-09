"""The mine's hourly production workbook into the Hourly Production form's tables.

WHAT IT READS. "Hourly production Report.xlsx": one sheet per day, the date in
A1 ("Dt:-01.11.26"), working points across row 2, the 24 hourly slots in rows
3-26 (05-06 AM first, as the sheet's A/B/C shifts run), the five mid-day relay
slots in rows 27-31, and the sheet's own A/B/C/MID/Total sub-totals in rows
32-36. Remarks and KAM are the two columns headed so.

WHAT IT WRITES. mines_hourly_trip and mines_hourly_note, exactly as the form
would have stored them, with entry_id = ACTOR so the whole import can be found
-- and removed -- by that one value:

    DELETE FROM minehub.mines_hourly_trip  WHERE entry_id = 'import-hourly-workbook';
    DELETE FROM minehub.mines_hourly_note  WHERE entry_id = 'import-hourly-workbook';
    DELETE FROM minehub.mines_hourly_point WHERE entry_id = 'import-hourly-workbook';

A DAY ALREADY IN THE FORM IS NEVER TOUCHED. If a day has any trip or note in
the database it is skipped whole and said so: what somebody typed wins over a
spreadsheet.

THE COLUMNS. Each heading is matched to a working point by its name (spaces and
case ignored), then through ALIASES -- the renames seen in the workbook, where
the same column carries a new heading from one day on. A heading that matches
nothing becomes a new point, created RETIRED (is_active = FALSE): the form
shows a retired column only on the days it carries trips, so the import adds
nothing to today's entry screen. Its material is read from the heading by
MATERIAL_RULES; where the heading gives an mRL it is kept.

Two columns on one sheet with the same heading (the sheet has two N.WEST OB)
are added together into the one point.

A hidden column's zeros are not stored -- a stored 0 would make the form show
the column on that day, and the sheet's own reader never saw it.

RECONCILIATION. Before anything is written every column's hourly figures are
summed per shift and compared with the sheet's own A/B/C/MID/Total rows. A
sheet that does not reconcile is reported and not imported.

Usage:
    python minehub/import_hourly_workbook.py PATH            # dry run: report only
    python minehub/import_hourly_workbook.py PATH --apply    # write
    python minehub/import_hourly_workbook.py PATH --verify   # write inside a transaction,
                                                             # run the Hourly MIS on it, roll back
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import openpyxl                         # noqa: E402
from sqlalchemy import text             # noqa: E402

import app.minehub_db as mh             # noqa: E402

ACTOR = "import-hourly-workbook"
UPTO: date | None = None   # --verify --upto: run the MIS to this day only

FIRST_HOUR_ROW = 3
HOUR_ROWS = 24
MID_ROWS = 5
SUBTOTAL_LABELS = {"a-shift": "A", "b-shift": "B", "c-shift": "C", "mid day": "MID", "total": "TOTAL"}

# Renames seen in the November 2026 workbook: the same column, a new heading.
# Read off the sheet by position (the column did not move, only its heading
# changed) -- written out so the mapping can be reviewed in one place.
ALIASES = {
    "west side 35mrl ore": "pit bottom 35mrl ore",        # sheet 01; renamed on 02
    "west side ore": "west side 80mrl ore",               # 17
    "west side ore(80mrl)": "west side 80mrl ore",        # 18 onwards
    "(south side) lg": "(s.west) lg",                     # 06 onwards
    "south side lg": "(s.west) lg",                       # 23 (brackets dropped for a day)
    "pit bottom 35mrl ob": "pit bottom ob",               # 08 onwards (mRL added)
    "pit bottom silt": "bottom silt",                     # 12 onwards
    "south top re-handling silt": "south top silt re-handling",   # 13 onwards (words reordered)
}

# A new column's material, from its heading. First match wins; the code is the
# portal's material_category.code, the material name its material.name.
MATERIAL_RULES = [
    (r"re-? ?handling|boulder", "REHANDLING", "Rehandling"),
    (r"\bsilt\b", "SILT", None),
    (r"\blg\b", "ORE", "LG"),
    (r"\bore\b", "ORE", None),
    (r"\bob\b", "OVERBURDEN", "OB"),
    (r"cobp", "COB", None),
]
FALLBACK_CATEGORY = "MISC"


def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def clean_label(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def sheet_date(ws) -> date:
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", str(ws["A1"].value or ""))
    if not m:
        raise ValueError(f"sheet {ws.title}: no date in A1 ({ws['A1'].value!r})")
    d, mo, y = (int(x) for x in m.groups())
    return date(2000 + y if y < 100 else y, mo, d)


def num(v) -> int | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def parse_sheet(ws, hour_slots: list[str], mid_slots: list[str]) -> dict:
    hdr = {}
    rem_col = kam_col = None
    for c in ws[2]:
        n = norm(c.value)
        if not n:
            continue
        if n == "remarks":
            rem_col = c.column
        elif n == "kam":
            kam_col = c.column
        else:
            hdr[c.column] = {"label": clean_label(c.value), "key": n,
                             "hidden": bool(ws.column_dimensions[c.column_letter].hidden)}
    slot_rows = list(zip(hour_slots, range(FIRST_HOUR_ROW, FIRST_HOUR_ROW + HOUR_ROWS)))
    slot_rows += list(zip(mid_slots, range(FIRST_HOUR_ROW + HOUR_ROWS, FIRST_HOUR_ROW + HOUR_ROWS + MID_ROWS)))

    cells = []   # (slot, col, trips)
    for slot, r in slot_rows:
        for col, h in hdr.items():
            v = num(ws.cell(r, col).value)
            if v is None or (v == 0 and h["hidden"]):
                continue
            cells.append((slot, col, v))
    notes = []
    for slot, r in slot_rows[:HOUR_ROWS]:
        rem = str(ws.cell(r, rem_col).value or "").strip() if rem_col else ""
        kam = str(ws.cell(r, kam_col).value or "").strip() if kam_col else ""
        if rem or kam:
            notes.append((slot, rem or None, kam or None))

    # the sheet's own sub-totals
    sub = {}
    for r in range(FIRST_HOUR_ROW + HOUR_ROWS + MID_ROWS, ws.max_row + 1):
        lab = SUBTOTAL_LABELS.get(norm(ws.cell(r, 1).value))
        if lab:
            sub[lab] = {col: num(ws.cell(r, col).value) or 0 for col in hdr}
    head_total = next((num(c.value) for c in ws[1][2:] if num(c.value) is not None), None)
    return {"hdr": hdr, "cells": cells, "notes": notes, "sub": sub, "head_total": head_total}


def reconcile(p: dict, shift_of: dict) -> list[str]:
    probs = []
    got = defaultdict(lambda: defaultdict(int))
    for slot, col, v in p["cells"]:
        got[shift_of[slot]][col] += v
    for col in p["hdr"]:
        tot = 0
        for g in ("A", "B", "C", "MID"):
            want = p["sub"].get(g, {}).get(col)
            have = got[g][col]
            tot += have
            if want is not None and want != have:
                probs.append(f"{p['hdr'][col]['label']}: {g} sheet {want} vs hours {have}")
        want = p["sub"].get("TOTAL", {}).get(col)
        if want is not None and want != tot:
            probs.append(f"{p['hdr'][col]['label']}: Total sheet {want} vs hours {tot}")
    if p["head_total"] is not None:
        all_ = sum(v for _, _, v in p["cells"])
        if all_ != p["head_total"]:
            probs.append(f"day total in row 1 {p['head_total']} vs cells {all_}")
    return probs


def material_for(label: str) -> tuple[str, str | None]:
    k = norm(label)
    for rx, cat, mat in MATERIAL_RULES:
        if re.search(rx, k):
            return cat, mat
    return FALLBACK_CATEGORY, None


def mrl_of(label: str) -> str | None:
    m = re.search(r"(\d+)\s*mrl", label, re.I)
    return m.group(1) if m else None


def run(path: Path, mode: str) -> int:
    wb = openpyxl.load_workbook(path, data_only=True)
    with mh.SessionLocal() as pg:
        slots = [dict(r._mapping) for r in pg.execute(text(
            "SELECT slot_code, start_time, shift_group, sort_order FROM minehub.mines_hourly_slot "
            "WHERE is_active ORDER BY sort_order"))]
        shift_of = {s["slot_code"]: s["shift_group"] for s in slots}
        hour_slots = [s["slot_code"] for s in sorted(
            (s for s in slots if s["shift_group"] in ("A", "B", "C")),
            key=lambda s: ("ABC".index(s["shift_group"]), s["sort_order"]))]
        mid_slots = [s["slot_code"] for s in slots if s["shift_group"] == "MID"]
        if len(hour_slots) != HOUR_ROWS or len(mid_slots) != MID_ROWS:
            print(f"The slot table has {len(hour_slots)} hourly and {len(mid_slots)} mid-day slots; "
                  f"the sheet has {HOUR_ROWS} and {MID_ROWS}. Stopping.")
            return 2

        known = {}
        for pid, lab in pg.execute(text(
                "SELECT point_id, label FROM minehub.mines_hourly_point WHERE merged_into IS NULL "
                "UNION SELECT l.point_id, l.label FROM minehub.mines_hourly_point_label l "
                "JOIN minehub.mines_hourly_point p USING (point_id) WHERE p.merged_into IS NULL")):
            known[norm(lab)] = pid
        cat_id = {c: i for i, c in pg.execute(text("SELECT material_category_id, code FROM minehub.material_category"))}
        mat_id = {(c, n): i for i, c, n in pg.execute(text(
            "SELECT m.material_id, mc.code, m.name FROM minehub.material m "
            "JOIN minehub.material_category mc USING (material_category_id)"))}
        filled = {r[0] for r in pg.execute(text(
            "SELECT report_date FROM minehub.mines_hourly_trip UNION SELECT report_date FROM minehub.mines_hourly_note"))}
        max_sort = pg.execute(text("SELECT COALESCE(max(sort_order), 0) FROM minehub.mines_hourly_point")).scalar()

        sheets, bad, skipped = [], [], []
        for ws in wb.worksheets:
            d = sheet_date(ws)
            p = parse_sheet(ws, hour_slots, mid_slots)
            probs = reconcile(p, shift_of)
            if probs:
                bad.append((ws.title, d, probs))
                continue
            if d in filled:
                skipped.append((ws.title, d))
                continue
            sheets.append((ws.title, d, p))

        # map headings to points
        new_points: dict[str, dict] = {}
        mapping: dict[str, str] = {}
        for _, d, p in sheets:
            for h in p["hdr"].values():
                k = h["key"]
                target = k if k in known else ALIASES.get(k)
                if target in known:
                    mapping[k] = f"point {known[target]}" + ("" if target == k else f" (alias of {target!r})")
                elif k not in new_points:
                    cat, mat = material_for(h["label"])
                    new_points[k] = {"label": h["label"], "cat": cat, "mat": mat, "mrl": mrl_of(h["label"]),
                                     "first": d}
                    mapping[k] = f"NEW {cat}" + (f"/{mat}" if mat else "")

        print(f"Workbook: {path.name} — {len(wb.worksheets)} sheets")
        print(f"  to import : {len(sheets)} days ({sheets[0][1] if sheets else '-'} .. {sheets[-1][1] if sheets else '-'})")
        print(f"  skipped   : {len(skipped)} days already in the form {[str(d) for _, d in skipped]}")
        print(f"  not reconciled: {len(bad)}")
        for t, d, probs in bad:
            print(f"    sheet {t} ({d}):")
            for x in probs[:8]:
                print(f"      {x}")
        print("  columns:")
        for k, v in sorted(mapping.items()):
            print(f"    {k!r:40s} -> {v}")
        n_trips = sum(len(p["cells"]) for _, _, p in sheets)
        n_notes = sum(len(p["notes"]) for _, _, p in sheets)
        print(f"  rows: {n_trips} trip cells, {n_notes} notes, {len(new_points)} new retired points")

        if mode == "dry":
            print("\nDry run: nothing written.")
            return 0

        pg.execute(text("SET LOCAL lock_timeout = '5s'"))
        for i, (k, np) in enumerate(sorted(new_points.items(), key=lambda kv: kv[1]["first"])):
            cid = cat_id.get(np["cat"]) or cat_id.get(FALLBACK_CATEGORY)
            mid = mat_id.get((np["cat"], np["mat"])) if np["mat"] else None
            pid = pg.execute(text("""
                INSERT INTO minehub.mines_hourly_point
                    (label, mrl, material_category_id, material_id, is_active, sort_order, entry_id, updated_by)
                VALUES (:l, :mrl, :c, :m, FALSE, :so, :a, :a) RETURNING point_id"""),
                {"l": np["label"], "mrl": np["mrl"], "c": cid, "m": mid,
                 "so": max_sort + 10 * (i + 1), "a": ACTOR}).scalar()
            pg.execute(text("""INSERT INTO minehub.mines_hourly_point_label (point_id, valid_from, label, entry_id)
                               VALUES (:p, DATE '1900-01-01', :l, :a) ON CONFLICT DO NOTHING"""),
                       {"p": pid, "l": np["label"], "a": ACTOR})
            known[k] = pid

        for _, d, p in sheets:
            agg = defaultdict(int)
            for slot, col, v in p["cells"]:
                k = p["hdr"][col]["key"]
                pid = known.get(k) or known.get(ALIASES.get(k))
                agg[(slot, pid)] += v
            pg.execute(text("""
                INSERT INTO minehub.mines_hourly_trip (report_date, slot_code, point_id, trips, entry_id, updated_by)
                VALUES (:d, :s, :p, :t, :a, :a)"""),
                [{"d": d, "s": s, "p": pid, "t": min(t, 999), "a": ACTOR} for (s, pid), t in agg.items()])
            if p["notes"]:
                pg.execute(text("""
                    INSERT INTO minehub.mines_hourly_note (report_date, slot_code, remarks, kam, entry_id, updated_by)
                    VALUES (:d, :s, :r, :k, :a, :a)"""),
                    [{"d": d, "s": s, "r": r, "k": k, "a": ACTOR} for s, r, k in p["notes"]])

        if mode == "verify":
            from app.database import SessionLocal as CorpSession
            from app.services import hourly_mis
            fd, td = sheets[0][1], (UPTO or sheets[-1][1])
            with (CorpSession() if CorpSession else _null()) as db:
                out = hourly_mis.get_dashboard(pg, db, fd, td)
            v = out["views"]["R"]
            print("\nHourly MIS on the imported data (rolled back afterwards):")
            print("  day totals:", {x["d"][8:]: x["total"] for x in out["day_totals"]})
            print("  benchmark :", v["benchmark"], " mine rate", v["kpi"]["mine_rate"])
            print("  KPIs      :", {k: v["kpi"][k] for k in ("total_trips", "rain_hours", "wet_hours", "idle_hours", "rain_trips_lost")})
            print("  costing   :", {k: out["costing"][k] for k in ("rate", "value_per_trip", "ore_share", "rate_status")})
            print("  financial :", v["financial"]["trips_lost"], v["financial"]["value"])
            for k in v["kams"]:
                print(f"    {k['kam']:22s} idx {k['index']:.3f} score {k['score']:5.1f} {k['rating']:5s} shifts {k['shifts']} cons {k['consistency']}")
            for c in v["causes"]:
                print(f"    cause {c['cause']:18s} gap {c['gap']:7.1f} h {c['hours']}")
            pg.rollback()
            print("Rolled back: nothing written.")
            return 0

        pg.commit()
        print(f"\nWritten: {len(new_points)} points, {n_trips} trip cells, {n_notes} notes, entry_id = {ACTOR!r}.")
        return 0


class _null:
    def __enter__(self):
        return None

    def __exit__(self, *a):
        return False


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("path", type=Path)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true", help="write to the database")
    g.add_argument("--verify", action="store_true", help="write inside a transaction, run the MIS, roll back")
    ap.add_argument("--upto", type=date.fromisoformat, help="with --verify: last day of the MIS period")
    a = ap.parse_args()
    UPTO = a.upto
    sys.exit(run(a.path, "apply" if a.apply else "verify" if a.verify else "dry"))
