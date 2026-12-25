"""The COB plant's shift lab analysis — read and write, in minehub.

WHAT THIS IS FOR. Three streams are sampled every shift at the COB plant: the
Feed going in, the Concentrate coming out, and the C.tailing thrown away. A
complete day is nine rows, 3 shifts x 3 core streams; 134 of the ~180 days
since June 2026 are complete, and partial days are ordinary -- the plant does
not always run three shifts -- so a missing cell is saved, never rejected.

TWO MORE STREAMS ARE OFFERED AND NOT EXPECTED. Feed dump (98 readings,
Dec 2025 to Nov 2026) and Fines tailing (2 readings in a year) are sampled
occasionally. Migration 250 gave cobp_sample_stream an is_optional flag so
they can be filed without making every ordinary day read short of nine.

WHAT IT REPLACES. balcorpdb.mines_cobp_sample_analysis, the last live MySQL
feed on this estate. Two readers depend on it, both in services/cob.py: the
COB panel's tailings grade, and the lab feed moisture that AMIRA's COB balance
is built on.

THE SHAPE IS NOT UNIFORM, AND THAT IS DATA, NOT CODE. Feed and Concentrate
take FeO and moisture; Tailing takes neither and never has -- across all 2,878
source rows, no Tailing row has ever carried a moisture reading. Which stream
asks for what lives on minehub.cobp_sample_stream, so adding a stream is an
INSERT rather than a release. That is how Feed dump and Fines tailing arrived
in migration 250, and it is how the sixth will arrive.

CR:FE IS NEVER TYPED. The column is GENERATED in the database from Cr2O3 and
FeO. Nothing here writes it; see migration 235 for why.

BLANK IS NOT ZERO. The varchar column this replaces could not tell "not
measured" from "measured as zero", and the two readers in cob.py resolve that
in OPPOSITE directions -- a zero tailings Cr2O3 is a real reading and is
averaged in, a zero feed moisture means nobody measured it and is excluded.
Here a blank is NULL and a zero is a zero, which is the whole point.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

SHIFTS = ("A", "B", "C")

#: Bounds come from what the plant has actually produced over a year, widened
#: to round numbers. They WARN, they do not refuse: an unusual shift is still
#: a shift, and a form that refuses the truth gets worked around.
EXPECTED = {
    "FEED":    {"cr2o3_pct": (10.0, 35.0), "feo_pct": (20.0, 45.0), "moisture_pct": (8.0, 25.0)},
    "CONC":    {"cr2o3_pct": (25.0, 52.0), "feo_pct": (15.0, 35.0), "moisture_pct": (15.0, 25.0)},
    "TAILING": {"cr2o3_pct": (0.0, 20.0)},
    # Measured over the 98 Feed dump rows in the source: Cr2O3 9.90-31.21,
    # FeO 27.30-41.82. Widened to round numbers like the three above.
    "FEED_DUMP": {"cr2o3_pct": (8.0, 35.0), "feo_pct": (25.0, 45.0),
                  "moisture_pct": (8.0, 25.0)},
    # Two rows exist, at 7.99 and 9.90. It is a tailing, so it is given the
    # tailing's range rather than a band drawn around two readings.
    "FINES_TAILING": {"cr2o3_pct": (0.0, 20.0)},
}


class CobEntryError(ValueError):
    """The day could not be saved, with every problem rather than the first."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


def streams(db: Session) -> list[dict[str, Any]]:
    """The streams the plant samples, and which figures each one takes."""
    rows = db.execute(text("""
        SELECT stream_code, label, sort_order, takes_feo, takes_moisture,
               moisture_required, is_optional
          FROM minehub.cobp_sample_stream
         WHERE status = 'ACTIVE'
         ORDER BY sort_order
    """)).mappings().all()
    return [dict(r) | {"expected": EXPECTED.get(r["stream_code"], {})} for r in rows]


def meta(db: Session) -> dict[str, Any]:
    """The form's shape, so the screen never hardcodes a list that would drift
    from the table it writes to."""
    return {"shifts": list(SHIFTS), "streams": streams(db)}


def read_day(db: Session, d: date) -> list[dict[str, Any]]:
    """Every cell filed for one production date."""
    rows = db.execute(text("""
        SELECT prod_date, shift, stream_code, cr2o3_pct, feo_pct, moisture_pct,
               crfe_ratio, analyst, remarks, revision, updated_at, updated_by
          FROM minehub.cobp_sample_analysis
         WHERE prod_date = :d
         ORDER BY shift, stream_code
    """), {"d": d}).mappings().all()
    return [dict(r) for r in rows]


def day_form(db: Session, d: date) -> dict[str, Any]:
    """Everything the entry screen needs for one day."""
    cells = read_day(db, d)
    by_key = {(c["shift"], c["stream_code"]): c for c in cells}
    st = streams(db)
    grid = [
        {"shift": s, "stream_code": x["stream_code"],
         "cell": by_key.get((s, x["stream_code"]))}
        for s in SHIFTS for x in st
    ]
    # AN OPTIONAL STREAM IS OFFERED, NOT EXPECTED. Feed dump ran for eleven
    # months and stopped; Fines tailing is filed about twice a year. Counting
    # them would make every ordinary day -- and every day already in the
    # table -- read short of its nine readings. Which streams are optional is
    # data on cobp_sample_stream (migration 250), not a list here.
    core = {x["stream_code"] for x in st if not x["is_optional"]}
    filed = sum(1 for c in cells if c["stream_code"] in core)
    extra = len(cells) - filed
    expected = len(SHIFTS) * len(core)
    return {
        "prod_date": d.isoformat(),
        "shifts": list(SHIFTS),
        "streams": st,
        "grid": grid,
        "filed": filed,
        "expected_cells": expected,
        # Counted and reported separately, so a Feed dump neither flatters the
        # day's tally nor disappears from it.
        "filed_optional": extra,
        "core_streams": len(core),
        # Said plainly, because a part-filed day is normal here and somebody
        # should not have to count the boxes to find out which.
        "complete": filed == expected,
    }


def _num(v: Any) -> float | None:
    """A typed figure, or None for blank. A blank is NOT a zero."""
    if v is None:
        return None
    s = str(v).strip()
    if s == "":
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        raise CobEntryError([f"{v!r} is not a number"])


def _check(cell: dict, rules: dict, problems: list[str], warnings: list[str]) -> None:
    where = f"shift {cell['shift']} {rules['label']}"
    cr = cell.get("cr2o3_pct")
    if cr is None:
        problems.append(f"{where}: Cr2O3 is required")
    for f, lbl in (("cr2o3_pct", "Cr2O3"), ("feo_pct", "FeO"), ("moisture_pct", "moisture")):
        v = cell.get(f)
        if v is None:
            continue
        if not (0 <= v <= 100):
            problems.append(f"{where}: {lbl} {v} is outside 0-100")
            continue
        lo, hi = (rules.get("expected") or {}).get(f, (None, None))
        if lo is not None and not (lo <= v <= hi):
            warnings.append(f"{where}: {lbl} {v} is outside the usual {lo}-{hi}")
    # The per-stream rules, held as data on cobp_sample_stream.
    if not rules["takes_feo"] and cell.get("feo_pct") is not None:
        problems.append(f"{where}: FeO is not recorded for this stream")
    if not rules["takes_moisture"] and cell.get("moisture_pct") is not None:
        problems.append(f"{where}: moisture is not recorded for this stream")
    if rules["moisture_required"] and cell.get("moisture_pct") is None:
        problems.append(f"{where}: moisture is required")


def save_day(db: Session, d: date, cells: list[dict[str, Any]], actor: str) -> dict[str, Any]:
    """Store or correct one day.

    EVERY PROBLEM, NOT THE FIRST. Somebody correcting a day should correct it
    once rather than discover the faults one save at a time.

    A cell that is sent empty is DELETED rather than stored as zeros -- that
    is how a row filed by mistake is taken back, and it is the only way to
    say "this shift was not sampled" once something has been filed.
    """
    if not actor:
        raise CobEntryError(["Nobody is signed in; the lab sheet records who filed it."])

    rules = {s["stream_code"]: s for s in streams(db)}
    problems: list[str] = []
    warnings: list[str] = []
    clean: list[dict] = []
    deletes: list[dict] = []

    seen: set[tuple[str, str]] = set()
    for raw in cells:
        shift = str(raw.get("shift") or "").strip().upper()
        code = str(raw.get("stream_code") or "").strip().upper()
        if shift not in SHIFTS:
            problems.append(f"{shift or '(blank)'} is not a shift")
            continue
        if code not in rules:
            problems.append(f"{code or '(blank)'} is not a stream the plant samples")
            continue
        if (shift, code) in seen:
            problems.append(f"shift {shift} {rules[code]['label']} was sent twice")
            continue
        seen.add((shift, code))

        try:
            cell = {"shift": shift, "stream_code": code,
                    "cr2o3_pct": _num(raw.get("cr2o3_pct")),
                    "feo_pct": _num(raw.get("feo_pct")),
                    "moisture_pct": _num(raw.get("moisture_pct")),
                    "analyst": (str(raw.get("analyst") or "").strip() or None),
                    "remarks": (str(raw.get("remarks") or "").strip() or None)}
        except CobEntryError as e:
            problems.append(f"shift {shift} {rules[code]['label']}: {e.problems[0]}")
            continue

        if all(cell[f] is None for f in ("cr2o3_pct", "feo_pct", "moisture_pct")):
            deletes.append(cell)          # wholly blank: take the row back
            continue
        _check(cell, rules[code], problems, warnings)
        clean.append(cell)

    if problems:
        raise CobEntryError(problems)

    written = 0
    for c in clean:
        db.execute(text("""
            INSERT INTO minehub.cobp_sample_analysis
                (prod_date, shift, stream_code, cr2o3_pct, feo_pct, moisture_pct,
                 analyst, remarks, entry_id, updated_by)
            VALUES (:d, :shift, :stream_code, :cr2o3_pct, :feo_pct, :moisture_pct,
                    :analyst, :remarks, :actor, :actor)
            ON CONFLICT (prod_date, shift, stream_code) DO UPDATE SET
                cr2o3_pct    = EXCLUDED.cr2o3_pct,
                feo_pct      = EXCLUDED.feo_pct,
                moisture_pct = EXCLUDED.moisture_pct,
                analyst      = EXCLUDED.analyst,
                remarks      = EXCLUDED.remarks,
                updated_at   = now(),
                updated_by   = EXCLUDED.updated_by,
                revision     = minehub.cobp_sample_analysis.revision + 1
        """), c | {"d": d, "actor": actor})
        written += 1

    removed = 0
    for c in deletes:
        removed += db.execute(text("""
            DELETE FROM minehub.cobp_sample_analysis
             WHERE prod_date = :d AND shift = :shift AND stream_code = :stream_code
        """), c | {"d": d}).rowcount or 0

    db.commit()
    logger.info("COB analysis %s: %d cell(s) filed, %d removed by %s", d, written, removed, actor)
    out = day_form(db, d)
    out["saved"] = written
    out["removed"] = removed
    out["warnings"] = warnings
    return out
