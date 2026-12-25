"""Reseed minehub.cobp_sample_analysis from balcorpdb.mines_cobp_sample_analysis.

WHY THIS EXISTS. Migration 235 moved the COB lab's shift analysis into minehub
and seeded a year of history, but it seeded three of the source's FIVE
Sampling_Type values. 100 readings -- 98 'Feed dump' and 2 'Fines tailing' --
had no stream to land on and were dropped without a word. The seed also ran
once, on 17 December 2026, and the lab has gone on writing to MySQL since.

Migration 250 adds the two streams. This reseeds every row.

THE RULES, AND WHY EACH ONE. The source is varchar throughout, so it cannot
tell "measured as zero" from "nobody measured it". Resolving that is the whole
job here, and it is resolved per FIGURE, not per row:

  Cr2O3     is always a reading. It is never '0' anywhere in the 2,878 source
            rows -- checked, not assumed -- so there is no ambiguity to
            resolve. 'NA' is the only blank it takes.

  FeO       of exactly zero is impossible in chromite, so a literal '0' means
            nobody measured it and is stored as NULL. 908 of 916 C.tailing
            rows are that zero.

  moisture  likewise: 0.000% moisture is not a reading, it is an empty box.
            889 rows hold it. This matters more than it looks -- AMIRA's COB
            mass balance divides by the feed moisture, and averaging those
            zeros in would move the year's feed moisture from 16.24% to
            15.72% and 14 July 2026 from 16.70% to 5.57%.

  A figure the stream does not take is dropped, whatever the source holds.
  Which stream takes what is data on cobp_sample_stream, read at run time.

  A row with no Cr2O3 at all is SKIPPED, not stored as zeros. There is
  exactly one (29 Dec 2025 shift B Feed dump, every field 'NA'), and skipping
  it is what the entry form itself does with a wholly blank cell.

WHAT IT DOES NOT PRESERVE, BECAUSE THERE IS NOTHING TO PRESERVE. Every row in
the table is revision 1 and updated_by 'imos-backfill' -- nobody has ever
corrected one through the form. Verified before this was written. If that
stops being true, this script will say so and refuse: see _guard_hand_edits.

USAGE
    python minehub/tools/reseed_cob_analysis.py            # rehearse, roll back
    python minehub/tools/reseed_cob_analysis.py --apply    # commit
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from sqlalchemy import text                                   # noqa: E402
from app.database import SessionLocal as MySQLSession         # noqa: E402
from app.minehub_db import SessionLocal as PGSession, engine  # noqa: E402

#: Source Sampling_Type -> minehub stream_code. Every value the source holds
#: is named here; an unknown one stops the run rather than being skipped.
STREAM_OF = {
    "Feed":          "FEED",
    "Conc":          "CONC",
    "C.tailing":     "TAILING",
    "Feed dump":     "FEED_DUMP",
    "Fines tailing": "FINES_TAILING",
}

#: What the source writes when the box was left empty.
BLANKS = {"", "NA", "N/A", "-", "NIL"}


def _num(v, *, zero_is_blank: bool):
    """A figure, or None. '9.' parses; 'NA' does not; '0' depends."""
    if v is None:
        return None
    s = str(v).strip()
    if s == "" or s.upper() in BLANKS:
        return None
    try:
        f = float(s)
    except ValueError:
        raise ValueError(f"{v!r} is not a number")
    if zero_is_blank and f == 0:
        return None
    if not (0 <= f <= 100):
        raise ValueError(f"{f} is outside 0-100")
    return round(f, 3)


def _guard_hand_edits(pg) -> None:
    edited = pg.execute(text("""
        SELECT prod_date, shift, stream_code, revision, updated_by
          FROM minehub.cobp_sample_analysis
         WHERE revision > 1
         ORDER BY prod_date
    """)).fetchall()
    if edited:
        print(f"\nREFUSING: {len(edited)} row(s) have been corrected through the "
              f"form and a reseed would overwrite the correction:")
        for r in edited[:20]:
            print("   ", tuple(r))
        print("Reconcile those by hand first, or exclude them deliberately.")
        sys.exit(1)


def main(apply: bool) -> None:
    print(f"target: {engine.url.host} {engine.url.database}")
    my, pg = MySQLSession(), PGSession()
    _guard_hand_edits(pg)

    rules = {
        r[0]: {"takes_feo": r[1], "takes_moisture": r[2]}
        for r in pg.execute(text("""
            SELECT stream_code, takes_feo, takes_moisture
              FROM minehub.cobp_sample_stream WHERE status = 'ACTIVE'"""))
    }
    missing = set(STREAM_OF.values()) - set(rules)
    if missing:
        print(f"REFUSING: {sorted(missing)} not in cobp_sample_stream. "
              f"Apply migration 250 first.")
        sys.exit(1)

    src = my.execute(text("""
        SELECT Prod_date, Shift, Sampling_Type, moistures, Cr2O3, FeO,
               Analysis_Name, Entry_Id, Entry_Date
          FROM mines_cobp_sample_analysis
         ORDER BY Prod_date, Shift, Sampling_Type
    """)).fetchall()
    print(f"source rows: {len(src)}")

    rows, skipped, dropped, bad = [], [], [], []
    for d, shift, stype, moist, cr, feo, analyst, eid, edate in src:
        code = STREAM_OF.get(stype)
        if code is None:
            bad.append((d, shift, f"unknown Sampling_Type {stype!r}"))
            continue
        if shift not in ("A", "B", "C"):
            bad.append((d, shift, f"not a shift: {shift!r}"))
            continue
        try:
            cr_v = _num(cr, zero_is_blank=False)
            feo_v = _num(feo, zero_is_blank=True)
            moi_v = _num(moist, zero_is_blank=True)
        except ValueError as e:
            bad.append((d, shift, f"{code}: {e}"))
            continue
        if cr_v is None:
            skipped.append((d, shift, code))
            continue
        if feo_v is not None and not rules[code]["takes_feo"]:
            dropped.append((d, shift, code, "FeO", feo_v))
            feo_v = None
        if moi_v is not None and not rules[code]["takes_moisture"]:
            dropped.append((d, shift, code, "moisture", moi_v))
            moi_v = None
        rows.append({
            "d": d, "shift": shift, "code": code,
            "cr": cr_v, "feo": feo_v, "moi": moi_v,
            "analyst": (analyst or "").strip() or None,
            "eid": f"imos:{eid}" if eid is not None else "imos:unknown",
            "edate": edate,
        })

    if bad:
        print(f"\nREFUSING: {len(bad)} source row(s) could not be read:")
        for b in bad[:20]:
            print("   ", b)
        sys.exit(1)

    print(f"to write: {len(rows)}")
    print(f"skipped (no Cr2O3 at all): {len(skipped)} -> {skipped}")
    print(f"figures dropped because the stream does not take them: {len(dropped)}")
    for x in dropped:
        print("   ", x)

    before = pg.execute(text("SELECT count(*) FROM minehub.cobp_sample_analysis")).scalar()
    pg.execute(text("SET lock_timeout = '5s'"))
    pg.execute(text("DELETE FROM minehub.cobp_sample_analysis"))
    pg.execute(text("""
        INSERT INTO minehub.cobp_sample_analysis
            (prod_date, shift, stream_code, cr2o3_pct, feo_pct, moisture_pct,
             analyst, entry_id, entry_date, updated_at, updated_by, revision)
        VALUES (:d, :shift, :code, :cr, :feo, :moi,
                :analyst, :eid, COALESCE(:edate, now()), now(), 'imos-reseed-250', 1)
    """), rows)
    after = pg.execute(text("SELECT count(*) FROM minehub.cobp_sample_analysis")).scalar()
    print(f"\nrows {before} -> {after}")

    print("\nper stream:")
    for r in pg.execute(text("""
        SELECT s.stream_code, s.is_optional, count(a.*) n,
               count(a.feo_pct) feo, count(a.moisture_pct) moi,
               min(a.prod_date), max(a.prod_date)
          FROM minehub.cobp_sample_stream s
          LEFT JOIN minehub.cobp_sample_analysis a USING (stream_code)
         GROUP BY 1,2 ORDER BY 1""")):
        print(f"   {r[0]:14s} optional={str(r[1]):5s} n={r[2]:4d} feo={r[3]:4d} "
              f"moisture={r[4]:4d}  {r[5]}..{r[6]}")

    if apply:
        pg.commit()
        print("\nCOMMITTED")
    else:
        pg.rollback()
        print(f"\nROLLED BACK (rehearsal). Live rows: "
              f"{pg.execute(text('SELECT count(*) FROM minehub.cobp_sample_analysis')).scalar()}")


if __name__ == "__main__":
    main("--apply" in sys.argv)
