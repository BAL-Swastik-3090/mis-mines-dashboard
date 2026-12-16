"""What the ore became — ferrochrome produced, and its analysis.

The last link in the chain the End-to-End Quality page follows: the mine's
assay, then the receiving plant's assay of the same consignment, then this —
the metal that came out of the furnaces.

IT IS A SEPARATE SECTION, NOT MORE COLUMNS, because the grain is different and
there is no join between them. The consignment table is one row per stack per
despatch day; a furnace runs continuously on a blended bunker feed drawn from
many stacks at once, plus outsourced ore. No heat can be attributed to a stack,
and a column claiming otherwise would invent a traceability that does not exist.

    quantity   pp_prod_order_confirmation    WORK_CENTER LIKE 'FURNACE%'
    analysis   qm_inprocess_inspect_result   SHIFT '004', the daily composite

THE PRODUCTION DAY IS IN THE SAMPLE IDENTITY, NOT IN SAMPLEDATE. A composite is
assayed and filed the following morning: F4/COMP/27.09.2026 carries
SAMPLEDATE = 2026-09-28. Joining on SAMPLEDATE would attach every furnace's
analysis to the day after it ran, so the day is parsed out of the identity.

    F4/COMP/27.09.2026  ->  2026-09-27, furnace F4

Two spellings occur. A handful of identities were typed with colons —
F4/COMP/15:07:2026 — which is a keying slip, not a different meaning, so they
are normalised before parsing; that recovers 64 furnace-days that would
otherwise vanish. An older format, M&S/FEC/COMP/F1, carries no date at all and
stopped in June 2025; 480 such rows are left out because there is nothing in
them to date the production by.

WEIGHTED BY YIELD. A period average is weighted by the tonnes each furnace-day
produced, so a furnace that ran two days does not carry the same weight as one
that ran twenty-two.

BLANK MEANS NOT ASSAYED. Chromium and Silicon are measured on nearly every
furnace-day, Phosphorus on most, Carbon and Sulphur on about half. The missing
ones render blank rather than zero, as everywhere else on this page. Jabamoyee
produces metal but files no composite analysis at all, so its rows carry a yield
and no chemistry — shown that way deliberately, because leaving the plant out
would hide a tonne of production.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any, Iterable

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session
from app.services.sap_source import is_postgres as sap_is_postgres, sap_rows

# SAP plant codes. 1100 smelts on five furnaces, 1110 on one.
PLANTS: tuple[tuple[str, str], ...] = (
    ("1100", "Balasore"),
    ("1110", "Sukinda"),
)
PLANT_LABEL = dict(PLANTS)

# The daily composite. 001/002/003 are the three shifts; 004 is the day's
# composite sample, which is the one that describes what was produced.
COMPOSITE_SHIFT = "004"

# The characteristic as the response names it. Stored upper case, but compared
# through UPPER() so nothing depends on the column's collation. Both spellings
# of phosphorus appear in SAP's master data.
CHARS: dict[str, str] = {
    "CHROMIUM": "cr",
    "SILICON": "si",
    "CARBON": "c",
    "PHOSPHORUS": "p",
    "PHOSPHOROUS": "p",
    "SULPHUR": "s",
}
PARAMS = ("cr", "si", "c", "p", "s")

# The production day, dug out of the identity and tolerant of the colon typo.
# ── THE SAMPLE'S OWN DAY, SPELLED FOR EACH ENGINE ───────────────────────────
# SAMPLEIDENTITY carries the date: "F1/COMP/13.10.2026". Pulling it out needs
# two functions neither engine shares with the other -- MySQL has
# SUBSTRING_INDEX and STR_TO_DATE, Postgres has neither -- so unlike the
# furnace match above there is no single spelling to fall back on. The SQL has
# to know which engine it is about to run on; sap_source.is_postgres() is there
# for exactly this, and answers the same question sap_session() is about to.
#
# regexp_replace with a GREEDY '^.*' is the Postgres reading of
# SUBSTRING_INDEX(.., -1): everything after the LAST '/COMP/'. split_part
# would take the second field instead, which is the same thing only while no
# identity carries two -- none does today, and this does not depend on it.
_PROD_DAY_MY = (
    "STR_TO_DATE("
    "REPLACE(SUBSTRING_INDEX(SAMPLEIDENTITY, '/COMP/', -1), ':', '.'),"
    " '%d.%m.%Y')"
)
# A CAPTURE, NOT A STRIP, AND IT MATTERS. Postgres does not promise to apply
# the WHERE before the SELECT list, so this expression meets rows the
# LIKE '%/COMP/%' was supposed to have removed -- and to_date('F1') raises,
# taking the whole page with it. substring() returns NULL when the pattern
# does not match, and to_date(NULL) is NULL, so an unparseable identity drops
# out of the BETWEEN exactly as MySQL's STR_TO_DATE already made it.
# The pattern insists on dd.mm.yyyy for the same reason: 783 identities carry
# /COMP/ followed by something that is not a date.
_PROD_DAY_PG = (
    "to_date(replace(substring(SAMPLEIDENTITY from "
    r"'/COMP/([0-9]{2}[.:][0-9]{2}[.:][0-9]{4})$'"
    "), ':', '.'), 'DD.MM.YYYY')"
)

_YIELD_SQL = text("""
    -- ── DEDUPED, AND IT COSTS NOTHING TODAY ────────────────────────
    -- The OData feed stores every confirmation TWICE, once with a
    -- zero-padded confirmation number and once without: 0000909890 and
    -- 909890, same order, same counter, same date, same yield. Summing
    -- that feed raw gives 13,780 t for October against balcorpdb's
    -- 7,195 -- the same production counted under two spellings.
    --
    -- balcorpdb carries only the unpadded form, so this DISTINCT changes
    -- nothing here: 395 rows either way, 7,195 t either way, checked.
    -- It is in so that pointing this query at the feed later cannot
    -- silently double plant output. get_rehandling_daywise already
    -- deduplicates the same table on the same key.
    SELECT d, plant, work_center,
           SUM(CONFIRMED_YIELD)                              AS yield_t,
           COUNT(CASE WHEN REVERSE_IND IS NULL THEN 1 END)   AS taps
      FROM (
          SELECT DISTINCT ORDER_NO, CONFIRM_COUNTER, CONFIRMED_YIELD,
                 REVERSE_IND,
                 POSTING_DATE AS d, PLANT AS plant, WORK_CENTER AS work_center
            FROM pp_prod_order_confirmation
           WHERE POSTING_DATE BETWEEN :frm AND :to
             AND WORK_CENTER LIKE 'FURNACE%'
             AND PLANT IN :plants
      ) dedup
     GROUP BY d, plant, work_center
""").bindparams(bindparam("plants", expanding=True))

# The furnace codes SAMPLELOCATION may carry, replacing a MySQL REGEXP.
# F1-F9 rather than the five that exist today: a sixth furnace should appear
# when it is commissioned, not wait for somebody to remember this list. The
# chart only ever draws the furnaces the data actually contains.
FURNACE_CODES = [f"F{i}" for i in range(1, 10)]

def _analysis_sql(prod_day: str):
    """The composite-assay read, spelled for one engine."""
    return text(f"""
        SELECT PLANT              AS plant,
               SAMPLELOCATION     AS furnace,
               {prod_day}        AS d,
               UPPER(SHORTTEXTCHARA) AS chara,
               RESULT             AS val
          FROM qm_inprocess_inspect_result
         WHERE SHIFT = :shift
           AND PLANT IN :plants
           AND SAMPLEIDENTITY LIKE '%/COMP/%'
           -- REGEXP IS MySQL-ONLY. Postgres spells it `~`, and there is no
           -- operator both accept, so the pattern is enumerated instead.
           -- It must keep rejecting ' F1' -- a real value in this column, with a
           -- leading space -- which '^F[0-9]+$' rejected by anchoring at F.
           -- An IN list rejects it for the same reason, by exact match.
           AND SAMPLELOCATION IN :furnaces
           AND UPPER(SHORTTEXTCHARA) IN :chars
           AND {prod_day} BETWEEN :frm AND :to
""").bindparams(bindparam("plants", expanding=True),
                    bindparam("chars", expanding=True),
                    bindparam("furnaces", expanding=True))


_ANALYSIS_SQL_MY = _analysis_sql(_PROD_DAY_MY)
_ANALYSIS_SQL_PG = _analysis_sql(_PROD_DAY_PG)

# ── SUKINDA FILES THE SAME COMPOSITE UNDER A DIFFERENT NAME ─────────────────
# Balasore writes the identity as `F1/COMP/01.12.2026` -- furnace, marker, and
# the production day, which is what _analysis_sql digs out. Sukinda writes
# `COMPOSITE METAL`: no marker, no furnace, no date anywhere in the string.
# The `/COMP/` test above therefore removed every Sukinda row before anything
# else ran, and plant 1110's five chemistry columns were blank on the chart
# EVERY day while 526 composite rows sat in the table unread.
#
# WHY A SECOND QUERY RATHER THAN A WIDER WHERE. Widening the clause above was
# tried first and moved sixteen Balasore values. Not because it admitted a
# Balasore row -- the two patterns are disjoint, no Balasore identity begins
# `COMPOSITE` and no Sukinda identity contains `/COMP/` -- but because 88
# Balasore day/furnace/characteristic groups hold TWO conflicting composite
# results, the query carries no ORDER BY, and `analysis[key][param] = value`
# lets whichever row came back last win. Editing the statement changed the
# plan, so a different row won. That non-determinism is a real defect and it
# is NOT this change's to settle -- one of the duplicates is often 0.0000, so
# picking a winner decides what the plant's published Carbon and Sulphur are.
# Leaving the statement above untouched, byte for byte, is what makes this
# change provably neutral for Balasore: same SQL, same data, same plan, same
# arbitrary-but-unchanged winner.
#
# The day comes from SAMPLEDATE, which both engines spell the same way. It is
# populated on all 526 Sukinda composite rows, and all 106 of its days match a
# day that already carries yield -- checked, because a day that joined to
# nothing would have looked exactly like this bug fixed.
#
# COMPOSITE HEAT is deliberately not matched. Sukinda files it 28 times and it
# carries Chromium and Silicon only, at a visibly higher Cr (avg 53.4 against
# METAL's 51.4), so it is not evidently the same material. It never shares a
# day with COMPOSITE METAL, so admitting it later cannot collide with
# anything -- but what it is should come from the plant, not from us.
_COMPOSITE_SQL = text("""
    SELECT PLANT              AS plant,
           SAMPLELOCATION     AS furnace,
           SAMPLEDATE         AS d,
           UPPER(SHORTTEXTCHARA) AS chara,
           RESULT             AS val
      FROM qm_inprocess_inspect_result
     WHERE SHIFT = :shift
       AND PLANT IN :plants
       AND SAMPLEIDENTITY = 'COMPOSITE METAL'
       AND SAMPLELOCATION IN :furnaces
       AND UPPER(SHORTTEXTCHARA) IN :chars
       AND SAMPLEDATE BETWEEN :frm AND :to
""").bindparams(bindparam("plants", expanding=True),
                bindparam("chars", expanding=True),
                bindparam("furnaces", expanding=True))


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


def _furnace(work_center: str) -> str:
    """FURNACE4 -> F4, which is how the lab names the sample location."""
    return "F" + work_center[len("FURNACE"):]


def _wavg(pairs: Iterable[tuple[float | None, float]]) -> float | None:
    """Yield-weighted mean, or None when nothing in the group carries a value."""
    num = den = 0.0
    for value, qty in pairs:
        if value is not None and qty > 0:
            num += value * qty
            den += qty
    return round(num / den, 3) if den else None


def _totals(rows: list[dict]) -> dict:
    if not rows:
        return {}
    out: dict[str, Any] = {
        "furnace_days": len(rows),
        "taps": sum(r["taps"] for r in rows),
        "yield_t": round(sum(r["yield_t"] for r in rows), 2),
    }
    for p in PARAMS:
        out[p] = _wavg([(r[p], r["yield_t"]) for r in rows])
        # How much of the tonnage the average actually covers. An average over
        # half the output is a different claim from one over all of it, and
        # Carbon and Sulphur are assayed on about half the furnace-days.
        covered = sum(r["yield_t"] for r in rows if r[p] is not None)
        out[f"{p}_covered_pct"] = (round(covered / out["yield_t"] * 100, 1)
                                   if out["yield_t"] else 0.0)
    return out


def get_plant_output(db: Session, frm: date, to: date) -> dict:
    """Ferrochrome produced per furnace per day, with the day's composite assay."""
    plants = [code for code, _ in PLANTS]

    produced = sap_rows(db, _YIELD_SQL, {
        "frm": frm, "to": to, "plants": plants,
    })

    analysis: dict[tuple, dict] = defaultdict(dict)
    # Which engine will answer decides which spelling is sent.
    analysis_sql = (_ANALYSIS_SQL_PG if sap_is_postgres(db) else _ANALYSIS_SQL_MY)
    for r in sap_rows(db, analysis_sql, {
        "frm": frm, "to": to, "plants": plants,
        "shift": COMPOSITE_SHIFT, "chars": list(CHARS),
        "furnaces": FURNACE_CODES,
    }):
        key = (r.plant, r.d, r.furnace)
        analysis[key][CHARS[r.chara]] = _f(r.val)

    # The composite-named read, for the plants that spell it that way. Keys
    # carry the plant and the two conventions never meet on one plant, so
    # this cannot overwrite anything the read above established.
    for r in sap_rows(db, _COMPOSITE_SQL, {
        "frm": frm, "to": to, "plants": plants,
        "shift": COMPOSITE_SHIFT, "chars": list(CHARS),
        "furnaces": FURNACE_CODES,
    }):
        analysis[(r.plant, r.d, r.furnace)][CHARS[r.chara]] = _f(r.val)

    rows: list[dict] = []
    for p in produced:
        furnace = _furnace(p.work_center)
        assayed = analysis.get((p.plant, p.d, furnace), {})
        rows.append({
            "date": p.d.isoformat(),
            "plant": p.plant,
            "plant_label": PLANT_LABEL.get(p.plant, p.plant),
            "furnace": furnace,
            # Reversals are stored as their own negative row, so summing every
            # row nets a cancelled tap out on its own. Only the taps themselves
            # are counted, not the reversal entries.
            "yield_t": round(float(p.yield_t or 0), 2),
            "taps": int(p.taps or 0),
            **{k: assayed.get(k) for k in PARAMS},
        })

    rows.sort(key=lambda r: (r["date"], r["plant"], r["furnace"]))
    totals = {code: _totals([r for r in rows if r["plant"] == code])
              for code, _ in PLANTS}
    totals["ALL"] = _totals(rows)
    return {
        "from": frm.isoformat(), "to": to.isoformat(),
        "plants": [{"key": c, "label": lbl} for c, lbl in PLANTS],
        "rows": rows,
        "totals": totals,
    }
