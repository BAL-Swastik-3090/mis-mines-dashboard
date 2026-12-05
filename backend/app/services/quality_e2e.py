"""End-to-end quality: what the mine despatched against what the plant received.

ONE ROW PER CONSIGNMENT — a stack (BATCH) on a despatch date. That is the grain
the mine's own reconciliation uses, and it is the grain at which the two labs
actually disagree.

THE KEY IS THE BATCH. Nothing else links the two halves: the mine's stack number
and SAP's batch are spelled differently in every other table, and the despatch
date does not survive the journey — the plant posts its receipt one, two or
three days later. BATCH is carried on every row of all four source tables.

WHERE EACH FIGURE COMES FROM
    quantity, trips   zsd_outbound_despatch   the gate record, one row per truck
    mines assay       pp_quality_inspection   PLANT 1200 (ore) / 1210 (COB), DY01
    plant assay       qm_quality_control      PLANT 1100, inspection 08, mvt 101
                      + qm_quality_control_result

CUSTOMERNO = 'BAL' IS NOT OPTIONAL. A stack ships to Balasore and to Jabamoyee
on the same day under the same batch. Batch I260130047 on 3 September is 42
trucks and 493.47 MT in total, of which only 25 trucks and 294.15 MT went to
Balasore — and the two consignments assay differently, 48.85 against 46.55
Cr2O3. Without the filter every figure on the row is wrong.

HOW A MULTI-DAY STACK IS SPLIT. Both labs assay per consignment, not per batch,
so the split is recoverable from the assay values themselves:

  mines  a consignment is one distinct (moisture, Cr2O3, FeO, Cr/Fe) tuple;
         it is matched to a despatch date by quantity, which ties exactly.
  plant  moisture is measured per shift, so it cannot form part of the key; a
         consignment is one distinct (Cr2O3, FeO, Cr/Fe) tuple with moisture
         weighted across its lots, matched to a despatch date by truck count.

Verified against the mine's own workbook for September 2026: 26 of 30 rows
reproduce trips, quantity and all four mines parameters exactly. Of the four
that do not, three are absent or partial in pp_quality_inspection at source and
one is a transcription slip in the workbook.

MISSING DATA STAYS MISSING. An unassayed half renders blank and fills in by
itself once the assay arrives. Nothing is defaulted to zero, because a zero here
reads as "the lab found none", which is a different claim entirely. LUMP is
permanently half-blank: SAP holds only moisture and Cr2O3 for it.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from datetime import date, timedelta
from typing import Any, Iterable

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session
from app.services.sap_source import (DESPATCHED,
                                     is_postgres as _is_postgres,
                                     one_row_per_truck, sap_one, sap_rows)

#: A reversed-and-reposted delivery is two gate rows for one truck. It
#: matters more here than anywhere else: this screen compares the gate
#: record against the mine's lab lot for lot, so ONE phantom truck is
#: enough to make a complete assay look incomplete and blank the column.
#: 24 November 2026 was exactly that -- 79 gate rows against 78 lots.
_ONE_TRUCK = one_row_per_truck()

# THE TWO DESTINATIONS, AND WHY EACH IS A PAIR.
#
# A stack is split between both plants on the same day under one batch number,
# and the two consignments genuinely assay differently — I260130047 on
# 3 September is 48.85 Cr2O3 for the 25 trucks that went to Balasore and 46.55
# for the 17 that went to Jabamoyee. So the gate record's customer and the
# receiving plant code must move together; crossing them compares trucks sent
# to one plant against ore assayed at the other.
#
# The pairing was not assumed. For every stack that shipped to both in the
# twelve days to 26 September, the truck counts line up exactly: 92/92 and
# 17/17 on I263004474, 68/68 and 20/20 on I263004524, and so on for seven
# stacks with no rounding.
DESTINATIONS: tuple[tuple[str, str, str], ...] = (
    # key          customer      receiving plant
    ("BAL",        "BAL",        "1100"),
    ("JABAMOYEE",  "JABAMOYEE",  "1110"),
)
DEST_LABEL = {"BAL": "Balasore", "JABAMOYEE": "Sukinda"}

# Mine-side inspection lots. 1200 is the mine, 1210 the COB plant; DY01 is the
# despatch yard, which is what separates a despatch assay from any other.
# There is no destination column here — the mine assays each consignment
# separately, so the two are told apart by quantity.
MINE_PLANTS = ("1200", "1210")
MINE_STORAGE = "DY01"

# Plant-side receipt: goods receipt (101) against a stock-transfer inspection
# (08). Type 02 also carries an assay for these batches, but it is the MINE's
# figure copied across at issue — joining to it would compare the mine against
# itself and report no variance at all.
PLANT_INSPECTION = "08"
PLANT_MOVEMENT = "101"

# SAP spells the characteristic differently per material ("Cr2O3" for ore,
# "CR2O3" for concentrate), so comparisons fold to upper case rather than
# relying on the column's collation.
CHARS = {
    "MOISTURE": "moisture",
    "CR2O3": "cr2o3",
    "FEO": "feo",
    "CR/FE RATIO": "cr_fe",
}
PARAMS = ("moisture", "cr2o3", "feo", "cr_fe")

GRADES = {
    "40-52% CHROME ORE": "MG",
    "+52% CHROME ORE": "HG",
    "LOW GRADE ORE(-40%CR2O3)": "LG",
    "CONCENTRATE WITH STD MOISTURE": "COB",
    "LUMP -100MM -40% CR2O3": "LUMP",
}

# WHAT A STACK NUMBER LOOKS LIKE: a month letter then the serial, e.g.
# I263004474. Finished product moves under the same gate record with a
# date-prefixed batch — 030626F712, 250926S101 — usually one or two trucks of
# ferrochrome, briquettes or chips.
#
# The material would normally exclude those, and does, but only once one of
# the labs has posted an assay to read a material from. Before that a non-ore
# batch is indistinguishable from a stack despatched this morning, and would
# sit on the screen as a blank row. The shape is the only thing available at
# that moment, and it is safe: of every batch the mine's own lab assayed at
# DY01 between January 2025 and September 2026, NOT ONE fails this pattern.
STACK_SHAPE = "^[A-Za-z][0-9]{6,}$"

# Quantities are compared with a tolerance rather than for equality. 50 kg is
# far below one truck, so it cannot merge two consignments by accident.
QTY_TOL = 0.05

# How many lots either side of a partial despatch the subset search will try.
# A lab split is one or two trucks, never ten: beyond that it is not a split,
# and the search would stop being cheap on a 105-lot group.
SUBSET_MAX_LOTS = 3

# How far either side of the window to look for a stack's other despatch days.
BATCH_PAD_DAYS = 60


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


def _wavg(pairs: Iterable[tuple[float | None, float]]) -> float | None:
    """Quantity-weighted mean, or None when nothing in the group carries one."""
    num = den = 0.0
    for value, qty in pairs:
        if value is not None:
            num += value * qty
            den += qty
    return round(num / den, 2) if den else None


def _char_cols(expr: str, alias: str = "") -> str:
    """One MAX(CASE ...) column per inspection characteristic."""
    a = f"{alias}." if alias else ""
    return ",\n               ".join(
        f"MAX(CASE WHEN UPPER({a}SHORT_TEXT_INS_CHAR) = '{code}' "
        f"THEN {expr} END) AS {col}"
        for code, col in CHARS.items()
    )


def _despatches(db: Session, customer: str, frm: date, to: date,
                batches: list[str] | None = None) -> list[dict]:
    """One row per stack per despatch day, from the gate record.

    With `batches`, the window is ignored for those stacks and every despatch
    day is returned. Allocating plant lots needs the batch's whole despatch
    history: a stack sent on 30 August and again on 2 September would otherwise
    hand September's row the August trucks' assay.
    """
    if batches is not None and not batches:
        return []
    clause = ("AND BATCH IN :batches AND GATEOUTDATE BETWEEN :frm AND :to"
              if batches is not None
              else "AND GATEOUTDATE BETWEEN :frm AND :to")
    if batches is not None:
        # Widen, don't remove, the window. A stack is despatched over days, not
        # months, so a pad covers the whole of one — while keeping the scan off
        # a 59,000-row table and away from an identically numbered batch in
        # another year.
        frm, to = frm - timedelta(days=BATCH_PAD_DAYS), to + timedelta(days=BATCH_PAD_DAYS)
    # ── REGEXP IS MySQL's SPELLING, ~ IS POSTGRES'S ─────────────────────────
    # Neither engine understands the other's operator, and there is no third
    # spelling both accept -- SIMILAR TO is Postgres-only, and the pattern
    # ("a letter, then six or more digits") cannot be written as a LIKE. So
    # the operator is chosen from the session that is about to run the query,
    # which is why this one builds its SQL inside the `with` rather than
    # going through sap_rows().
    _re = "~" if _is_postgres(db) else "REGEXP"
    sql = text(f"""
        SELECT BATCH AS batch, GATEOUTDATE AS d, COUNT(*) AS trips,
               SUM(CAST(NULLIF(TRIM(NETWEIGHT),'') AS DECIMAL(14,3))) AS qty
          FROM zsd_outbound_despatch
         WHERE CUSTOMERNO = :cust
           AND BATCH IS NOT NULL AND BATCH <> ''
           AND BATCH {_re} '{STACK_SHAPE}'
           AND {_ONE_TRUCK}
           AND {DESPATCHED}
           {clause}
         GROUP BY BATCH, GATEOUTDATE
         ORDER BY GATEOUTDATE, BATCH
    """)
    params: dict[str, Any] = {"cust": customer}
    if batches is not None:
        sql = sql.bindparams(bindparam("batches", expanding=True))
        params["batches"] = batches
    params |= {"frm": frm, "to": to}
    rows = sap_rows(db, sql, params)
    return [
        {"batch": r.batch.strip(), "date": r.d, "trips": int(r.trips),
         "qty": round(float(r.qty or 0), 2)}
        for r in rows
    ]


def _mine_lots(db: Session, batches: list[str]) -> dict[str, list[dict]]:
    """Mine despatch assay, one entry per inspection lot — one truck."""
    if not batches:
        return {}
    sql = text(f"""
        SELECT BATCH AS batch, LOT_NUMBER AS lot,
               MAX(ACTUAL_LOT_QUANTITY) AS qty,
               MAX(MATERIAL_DESC) AS material,
               {_char_cols('RESULT')}
          FROM pp_quality_inspection
         WHERE PLANT IN :plants AND STORAGE_LOCATION = :loc
           AND BATCH IN :batches
         GROUP BY BATCH, LOT_NUMBER
    """).bindparams(
        bindparam("plants", expanding=True),
        bindparam("batches", expanding=True),
    )
    rows = sap_rows(db, sql, {
        "plants": list(MINE_PLANTS), "loc": MINE_STORAGE,
        "batches": batches,
    })
    out: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        out[r.batch.strip()].append({
            "lot": str(r.lot), "qty": float(r.qty or 0), "material": r.material,
            **{p: _f(getattr(r, p)) for p in PARAMS},
        })
    return out


def _plant_lots(db: Session, plant: str,
                batches: list[str]) -> dict[str, list[dict]]:
    """Plant receipt assay, one entry per inspection lot — one truck."""
    if not batches:
        return {}
    sql = text(f"""
        SELECT h.BATCH AS batch, h.LOT_NUMBER AS lot,
               MAX(h.LOT_QUANTITY) AS qty,
               MAX(h.MATERIAL_DESC) AS material,
               {_char_cols('CAST(TRIM(r.RESULTS) AS DECIMAL(14,4))', 'r')}
          FROM qm_quality_control h
          JOIN qm_quality_control_result r ON r.LOT_NUMBER = h.LOT_NUMBER
         WHERE h.PLANT = :plant AND h.INSPECTION_TYPE = :insp
           AND h.MOVEMENT_TYPE = :mvt AND h.BATCH IN :batches
         GROUP BY h.BATCH, h.LOT_NUMBER
    """).bindparams(bindparam("batches", expanding=True))
    rows = sap_rows(db, sql, {
        "plant": plant, "insp": PLANT_INSPECTION,
        "mvt": PLANT_MOVEMENT, "batches": batches,
    })
    out: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        out[r.batch.strip()].append({
            "lot": str(r.lot), "qty": float(r.qty or 0), "material": r.material,
            **{p: _f(getattr(r, p)) for p in PARAMS},
        })
    return out


def _consign(lots: list[dict], by: tuple[str, ...]) -> list[dict]:
    """Collapse lots into consignments, grouped on the given parameters.

    Each group keeps its own quantity and truck count; a parameter outside
    `by` — moisture, on the plant side — is weighted across the group's lots.
    """
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for lot in lots:
        groups[tuple(lot[p] for p in by)].append(lot)
    out = []
    for members in groups.values():
        out.append({
            "qty": round(sum(m["qty"] for m in members), 2),
            "trips": len(members),
            "first": min(m["lot"] for m in members),
            "material": members[0]["material"],
            # WHICH lots, not just how many. A consignment that matches a group
            # SPENDS that group's lots, and the partial fill below may only use
            # what is left -- otherwise a stack that ships to both plants on one
            # day would hand the same assay to both.
            "lots": [m["lot"] for m in members],
            # The individual truck sizes, so a consignment that is only PART
            # of this group can be recognised -- see _match_by_qty attempt 4.
            # Sorted for a stable search order, never for meaning.
            "lot_qtys": sorted(m["qty"] for m in members),
            **{p: _wavg([(m[p], m["qty"]) for m in members]) for p in PARAMS},
        })
    return sorted(out, key=lambda g: g["first"])


def _merge_groups(members: tuple[dict, ...]) -> dict:
    """Two or three assay groups read as the one consignment they were.

    Weighted by tonnage, which is what _consign() already does within a group
    -- so a combination is summarised the same way whether the lab filed it as
    one group or several.
    """
    qty = round(sum(g["qty"] for g in members), 2)
    return {
        "qty": qty,
        "trips": sum(g["trips"] for g in members),
        "first": min(g["first"] for g in members),
        "material": members[0]["material"],
        "lots": [lot for g in members for lot in g.get("lots", [])],
        **{p: _wavg([(g[p], g["qty"]) for g in members]) for p in PARAMS},
    }


def _contains(group: dict, qty: float, trips: int) -> bool:
    """Could this consignment be PART of this group, and only part of it?

    True when the group holds strictly more trucks and more tonnage, and the
    difference can be made up out of the group's own lot sizes with the right
    number of trucks. Requiring the count as well as the tonnage is what makes
    it safe -- tonnage alone could be reached by any number of trucks, and
    would happily explain a consignment that has nothing to do with the group.
    """
    lots = group.get("lot_qtys") or []
    if len(lots) != group["trips"]:
        return False                      # a group we cannot account for
    if trips >= group["trips"] or qty >= group["qty"] + QTY_TOL:
        return False                      # not strictly smaller: not a subset
    drop_n = group["trips"] - trips
    # Search whichever side is fewer trucks. The two are complementary, so
    # finding one proves the other.
    if drop_n <= trips:
        want, take = round(group["qty"] - qty, 2), drop_n
    else:
        want, take = qty, trips
    if take > SUBSET_MAX_LOTS:
        return False
    return any(abs(sum(c) - want) < QTY_TOL
               for c in combinations(lots, take))


def _match_by_qty(groups: list[dict], qty: float,
                  trips: int | None = None) -> dict | None:
    """The consignment this day's despatch was. Ambiguity still yields nothing.

    Three attempts, in order, and every one of them refuses rather than
    guesses. The rule this replaces demanded that ONE assay group equal the
    whole day's tonnage, which is true for 56 of 64 October consignments and
    wrong for three of the rest -- not because an assay was missing, but
    because of how the lab happened to file it.

    1. EXACTLY ONE GROUP WITHIN TOLERANCE -- unchanged, and the common case.

    2. SEVERAL WITHIN TOLERANCE, ONE STRICTLY CLOSEST. QTY_TOL is 0.05 t,
       which is tight against a 1,452 t consignment and far too loose against
       an 11.9 t one: on 24 October a single-truck despatch of 11.91 t had two
       candidates, 11.91 and 11.89, and the old rule called that ambiguous and
       showed nothing. 11.91 matches to the tonne. Only a STRICT winner counts
       -- two equally close groups are a real ambiguity and still return None.

    3. A COMBINATION THAT ADDS UP EXACTLY. The lab sometimes files one
       despatch as two groups because one truck assayed differently: 24 Oct
       Jabamoyee is 190.17 t over 16 trucks, and the groups are 178.28 (15
       lots) and 11.89 (1 lot). Those sum to 190.17 over 16 lots exactly.

       BOTH the tonnage AND the truck count must agree, and the combination
       must be unique. The truck count is what makes this safe: tonnage alone
       could be assembled from groups that have nothing to do with each other,
       while tonnage AND count agreeing exactly is a split, not a coincidence.
       Two and three groups only -- beyond that it is not a lab split, and the
       search would stop being cheap.

    4. A SUBSET OF EXACTLY ONE GROUP. The mirror of attempt 3. There, one
       consignment had been filed as several groups and the fix was to add
       them up; here ONE GROUP IS SPLIT ACROSS SEVERAL DESPATCH DAYS, and
       adding cannot reach it. On 14 November K263004208 is 104 trips and
       1,227.38 t against a group of 105 lots and 1,239.08 t -- one assayed
       truck of 11.70 t that had not left the yard. Waiting does not help:
       the 14th will still read 104 trips when it does.

       THE ASSAY IS EXACT HERE, NOT APPROXIMATED. _consign groups on all
       four parameters, so every lot inside a group carries identical values
       and 104 of 105 reads precisely what 105 reads. There is no weighting
       judgement to get wrong, which is what makes this safe where matching
       on tonnage alone would not be.

       Whichever side is smaller is the one searched -- the lots dropped or
       the lots kept -- so the leftover truck's own day, 1 lot out of 105,
       costs the same as the day it was taken from. Two groups that could
       both contain the consignment are an ambiguity and still return None.

    What does not change: a consignment the lab has not assayed, or one where
    the answer is genuinely unclear, still renders blank. A borrowed figure is
    worse than a blank, because a blank says so.

    THE RETURNED DICT IS READ FOR ITS ASSAY AND ITS MATERIAL, NOTHING ELSE.
    A row's trips and tonnage come from the gate record, never from the match
    -- which is why attempt 4 can hand back the whole group although the
    consignment was only part of it.
    """
    hits = [g for g in groups if abs(g["qty"] - qty) < QTY_TOL]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        hits.sort(key=lambda g: abs(g["qty"] - qty))
        if abs(hits[0]["qty"] - qty) < abs(hits[1]["qty"] - qty):
            return hits[0]
        return None                       # equally close: a real ambiguity

    if trips is None:
        return None
    for size in (2, 3):
        if len(groups) < size:
            break
        found = [c for c in combinations(groups, size)
                 if abs(sum(g["qty"] for g in c) - qty) < QTY_TOL
                 and sum(g["trips"] for g in c) == trips]
        if not found:
            continue
        # Same tie-break as above, for the same reason. 24 Oct Jabamoyee is
        # 190.17 t over 16 trucks and TWO combinations fit the tolerance --
        # 11.89 + 178.28 lands on 190.17 exactly, 11.91 + 178.28 on 190.19.
        # Refusing both because there were two would be refusing an exact
        # answer on account of a worse one sitting 0.02 t away.
        found.sort(key=lambda c: abs(sum(g["qty"] for g in c) - qty))
        if len(found) == 1:
            return _merge_groups(found[0])
        best = abs(sum(g["qty"] for g in found[0]) - qty)
        second = abs(sum(g["qty"] for g in found[1]) - qty)
        if best < second:
            return _merge_groups(found[0])
        return None                       # equally good: a real ambiguity

    candidates = [g for g in groups if _contains(g, qty, trips)]
    if len(candidates) == 1:
        return candidates[0]
    return None                           # none, or more than one: no answer


def _allocate(lots: list[dict], days: list[dict]) -> dict[int, list[dict]]:
    """Hand the plant's inspection lots to despatch days, in order.

    One lot is one truck on both sides, and the two sides agree on truck count
    for every stack checked across August and September 2026 — so taking the
    first day's worth of lots, then the second day's, reproduces the split.

    Grouping by assay value cannot do this on its own: the plant may assay a
    single day's consignment twice, on the two days it unloads it. Stack
    I263004474 arrives as 90 trucks on one despatch but two assay groups of 45,
    which the mine's own workbook reports as one weighted figure.

    `days` must be the stack's WHOLE despatch history, not just the window, or
    the first day inside the window inherits an earlier day's trucks.
    """
    lots = sorted(lots, key=lambda x: x["lot"])
    out: dict[int, list[dict]] = {}
    i = 0
    for idx, day in enumerate(days):
        take = lots[i:i + day["trips"]]
        if not take:
            break
        out[idx] = take
        i += day["trips"]
    return out


def _summarise(lots: list[dict]) -> dict:
    """Weighted assay over a set of lots, with moisture folded across shifts."""
    qty = round(sum(x["qty"] for x in lots), 2)
    return {
        "qty": qty, "trips": len(lots),
        "material": lots[0]["material"],
        **{p: _wavg([(x[p], x["qty"]) for x in lots]) for p in PARAMS},
    }


# -- A PARTLY ASSAYED CONSIGNMENT -------------------------------------------
#
# _match_by_qty answers "which assay group IS this consignment", and when the
# lab has filed only some of the trucks the answer is rightly none: 20 lots
# cannot equal a 60-truck despatch, no combination of groups can reach 60
# trips, and the subset rule needs a group LARGER than the consignment, not
# smaller. The row then rendered blank although 20 real assays existed.
#
# The mine asked for those 20 to be shown, averaged over whatever has been
# filed. This does that -- under one restriction, which is what keeps it from
# repeating the "borrowed figure" mistake the module was built to avoid.
#
# -- LOTS ARE SPENT, AND ONLY WHAT IS LEFT MAY BE USED ----------------------
# An inspection lot says nothing about where its truck went. On 26 November
# 2026 stack K263004357 shipped 92 trucks to Balasore and 17 to Jabamoyee on
# the SAME DAY, and the lab had filed exactly 17 lots. Those 17 match the
# Jabamoyee consignment to the kilogram. Averaging "whatever has been filed"
# into the Balasore row would have put Jabamoyee's 41.36% against 92 trucks
# that had not been sampled at all.
#
# So a consignment that matches a group spends that group's lots, and only
# genuinely unclaimed lots are available here -- counted across BOTH
# destinations, because the competing consignment may be the other plant's.
#
# -- AND ONLY WHEN THERE IS ONE CLAIMANT ------------------------------------
# If two consignments of a stack are unassayed and some lots are spare, there
# is no fact anywhere that says whose they are. Splitting them by truck count
# would be a guess wearing a decimal point. Both stay blank, which is the same
# answer this module gives everywhere else it cannot tell.
def _fill_partial(rows: list[dict], mine_by_batch: dict[str, list[dict]],
                  claimed: dict[str, set]) -> None:
    """Fill blank mine assays from the lots nothing else has claimed.

    Mutates `rows`. A filled row carries mines["partial"], which is how every
    reader downstream -- the screen, the footer weighting, AMIRA -- knows the
    figure speaks for part of the consignment and not all of it.
    """
    blanks: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if all(r["mines"].get(p) is None for p in PARAMS):
            blanks[r["batch"]].append(r)

    for batch, waiting in blanks.items():
        if len(waiting) != 1:
            continue                      # nothing says whose the lots are
        spare = [l for l in mine_by_batch.get(batch, [])
                 if l["lot"] not in claimed.get(batch, set())]
        if not spare:
            continue
        row = waiting[0]
        got = _summarise(spare)
        for p in PARAMS:
            row["mines"][p] = got[p]
        row["mines"]["partial"] = {"lots": got["trips"], "qty": got["qty"]}


def _destination_rows(db: Session, key: str, customer: str, plant_code: str,
                      frm: date, to: date) -> tuple[
                          list[dict], dict[str, list[dict]], dict[str, set]]:
    """Every consignment sent to one plant, with both labs' assays.

    Returns the rows, the mine lots per stack, and the lot numbers already
    spoken for by a matched consignment -- the last two so the caller can fill
    a blank row from what is left over, once BOTH destinations have had their
    turn. See _fill_partial.
    """
    window = _despatches(db, customer, frm, to)
    batches = sorted({d["batch"] for d in window})
    # The whole despatch history of each stack, so plant lots line up.
    every = _despatches(db, customer, frm, to, batches=batches)
    mine = _mine_lots(db, batches)
    plant = _plant_lots(db, plant_code, batches)

    in_window = {(d["batch"], d["date"]) for d in window}
    by_batch: dict[str, list[dict]] = defaultdict(list)
    for d in every:
        by_batch[d["batch"]].append(d)

    rows: list[dict] = []
    claimed: dict[str, set] = defaultdict(set)
    for batch, days in by_batch.items():
        days.sort(key=lambda d: d["date"])
        # Mine: the assay tuple itself is the consignment, tied to a day by qty.
        mine_groups = _consign(mine.get(batch, []), PARAMS)
        plant_for = _allocate(plant.get(batch, []), days)

        for i, d in enumerate(days):
            if (batch, d["date"]) not in in_window:
                continue
            # THE QUANTITY MUST AGREE. There used to be a fallback here: where
            # a stack had exactly one assay group on file, it was used for
            # every despatch day of that stack. It never once helped and it
            # was wrong five times in 303 consignments — on 1 August
            # G263004718 wore an assay recorded against 11.93 MT across a
            # 68-truck, 802.62 MT despatch. A borrowed figure is worse than a
            # blank, because a blank says so.
            m = _match_by_qty(mine_groups, d["qty"], d["trips"])
            if m is not None:
                claimed[batch].update(m.get("lots", ()))
            lots = plant_for.get(i)
            p = _summarise(lots) if lots else None
            material = (m or p or {}).get("material")
            grade = GRADES.get((material or "").strip())
            # Finished alloy ships under the same gate record — one truck, a
            # batch like "010926ST93", and a material that is not ore. A known
            # material outside the grade list is not chrome ore from the mine.
            if material and grade is None:
                continue
            rows.append({
                "date": d["date"].isoformat(),
                "batch": batch,
                "grade": grade,
                "destination": key,
                # Quantity and trips RECEIVED mirror the despatched figures
                # until the plant's own gate record is wired in — see router.
                "mines": {"trips": d["trips"], "qty": d["qty"],
                          **{k: (m or {}).get(k) for k in PARAMS}},
                "plant": {"trips": d["trips"], "qty": d["qty"],
                          **{k: (p or {}).get(k) for k in PARAMS}},
            })
    return rows, mine, claimed


def get_quality_e2e(db: Session, frm: date, to: date) -> dict:
    """Mine despatch against plant receipt, both destinations, one row each.

    Every consignment is returned and tagged with where it went, rather than
    the caller choosing a destination. The screen switches between them without
    another round trip, and a total for one plant can never be built from the
    other plant's rows.
    """
    rows: list[dict] = []
    mine_by_batch: dict[str, list[dict]] = {}
    claimed: dict[str, set] = defaultdict(set)
    for key, customer, plant_code in DESTINATIONS:
        got, mine, spent = _destination_rows(db, key, customer, plant_code,
                                             frm, to)
        rows += got
        mine_by_batch.update(mine)
        for b, lots in spent.items():
            claimed[b].update(lots)

    # AFTER both destinations, never during. A stack that ships to Balasore and
    # Jabamoyee on one day has its lots claimed by whichever consignment they
    # actually match, and that may be the destination handled second.
    _fill_partial(rows, mine_by_batch, claimed)

    for r in rows:
        partial = r["mines"].get("partial")
        r["variance"] = {
            "qty": round(r["plant"]["qty"] - r["mines"]["qty"], 2),
            "trips": r["plant"]["trips"] - r["mines"]["trips"],
            # NO ASSAY VARIANCE AGAINST A PARTIAL MINE FIGURE. The plant half
            # is the whole consignment; the mine half is the trucks the lab
            # has reached. Subtracting one from the other produces a number
            # that looks like a grade difference and is mostly a sampling
            # difference -- and this column is the one the mine acts on.
            **{
                k: (None if partial
                    or r["mines"][k] is None or r["plant"][k] is None
                    else round(r["plant"][k] - r["mines"][k], 2))
                for k in PARAMS
            },
        }

    rows.sort(key=lambda r: (r["date"], r["batch"], r["destination"]))
    totals = {k: _totals([r for r in rows if r["destination"] == k])
              for k, _, _ in DESTINATIONS}
    totals["ALL"] = _totals(rows)
    return {
        "from": frm.isoformat(), "to": to.isoformat(),
        "destinations": [{"key": k, "label": DEST_LABEL[k], "plant": p}
                         for k, _, p in DESTINATIONS],
        "rows": rows, "totals": totals,
    }


#: The grade GRADES gives a consignment of beneficiated concentrate. It is the
#: COB plant's product, not a band of mine ore, and the two must not be summed:
#: see totals_by_stream below.
COB_GRADE = "COB"


def totals_by_stream(rows: list[dict]) -> dict[str, dict]:
    """The same footer totals, split into mine ore and COB concentrate.

    WHY THIS EXISTS. Inspection plant 1210 is the COB plant, and scoping the
    quality chain to 1200 alone was a real defect -- every tonne of concentrate
    went unassayed. Including it was right for this screen, which reports what
    left the mine. It was wrong for anything that reconciles ORE, because the
    two products then arrive summed: on April 2026 the combined figure is
    14,482.75 MT at 44.27%, where the mine's own workbook puts ore at 13,038.11
    at 44.97% and concentrate separately at 1,456.49 at 37.57%.

    AMIRA reads this rather than totals["ALL"], and the difference is not
    cosmetic -- it was 324 MT of contained chromium on one month, which is the
    whole of that month's COB despatch sitting inside the ore chain's loss.

    Takes the rows get_quality_e2e already built. Nothing is re-queried and the
    shape of either total is unchanged, so this cannot drift from the footer
    the screen prints.
    """
    return {
        "ore": _totals([r for r in rows if r.get("grade") != COB_GRADE]),
        "cob": _totals([r for r in rows if r.get("grade") == COB_GRADE]),
    }


def _totals(rows: list[dict]) -> dict:
    """The weighted-average footer, computed the way the mine computes it."""
    if not rows:
        return {}
    out: dict[str, Any] = {
        "trips": sum(r["mines"]["trips"] for r in rows),
        "mines_qty": round(sum(r["mines"]["qty"] for r in rows), 2),
        "plant_qty": round(sum(r["plant"]["qty"] for r in rows), 2),
    }
    # WEIGHTED BY WHAT WAS MEASURED, NOT BY WHAT LEFT THE GATE. A partly
    # assayed consignment carries the tonnage of the trucks the lab reached;
    # weighting its 20-truck average by all 60 trucks' tonnage would let a
    # third of a consignment speak for the whole of it in the footer, and in
    # AMIRA's chromium balance behind it.
    for side in ("mines", "plant"):
        for p in PARAMS:
            out[f"{side}_{p}"] = _wavg([
                (r[side][p],
                 (r[side].get("partial") or {}).get("qty", r[side]["qty"]))
                for r in rows])
    for p in PARAMS:
        a, b = out[f"mines_{p}"], out[f"plant_{p}"]
        out[f"var_{p}"] = None if a is None or b is None else round(b - a, 2)
    out["var_qty"] = round(out["plant_qty"] - out["mines_qty"], 2)
    return out


def mine_assay_by_consignment(
    db: Session, frm: date, to: date,
) -> dict[tuple[str, date, str], dict]:
    """The mine's despatch assay, per consignment, for every destination.

    EXPORTED SO THE EXECUTIVE SUMMARY READS THE SAME SPLIT THIS SCREEN SHOWS.
    It used to key the assay by (PO, BATCH) with no date at all, which averaged
    every lot ever filed under a stack and printed that against a single day's
    tonnage. A stack ships over several days and each day assays differently --
    J263004646 is 1.870 on 29 October, 2.072 on the 30th and 1.573 on the 31st
    -- so the figure for a past day kept moving as later trucks were assayed.
    Two screens disagreed, and neither of them held still.

    Only the mine half is read. The plant lots, the allocation and the variance
    are this screen's business and cost a second large query, so a caller that
    wants nothing but "what did the mine assay for this consignment" does not
    pay for them.

    The key is (destination, despatch date, batch) because all three are needed:
    one stack ships to both plants on the same day under one batch number, and
    the two consignments genuinely assay differently.

    A consignment the lab has not filed, or one whose quantity does not identify
    a group, is ABSENT from the result rather than carrying a borrowed figure.
    The caller renders it blank -- see _match_by_qty on why a blank is the
    honest answer.
    """
    out: dict[tuple[str, date, str], dict] = {}
    mine_by_batch: dict[str, list[dict]] = {}
    claimed: dict[str, set] = defaultdict(set)
    unmatched: list[tuple[tuple[str, date, str], dict]] = []

    # SAME TWO PHASES AS get_quality_e2e, AND FOR THE SAME REASON. This
    # function exists so the Executive Summary shows what the End-to-End
    # Quality screen shows; filling a partial assay in one and not the other
    # would put the two back out of step, which is the defect its docstring
    # above records.
    for key, customer, _plant in DESTINATIONS:
        days = _despatches(db, customer, frm, to)
        batches = sorted({d["batch"] for d in days})
        mine = _mine_lots(db, batches)
        mine_by_batch.update(mine)
        groups = {b: _consign(mine.get(b, []), PARAMS) for b in batches}
        for d in days:
            m = _match_by_qty(groups.get(d["batch"], []), d["qty"], d["trips"])
            ident = (key, d["date"], d["batch"])
            if m is None:
                unmatched.append((ident, d))
                continue
            claimed[d["batch"]].update(m.get("lots", ()))
            out[ident] = {
                "qty": m["qty"], "trips": m["trips"],
                "material": m["material"],
                **{p: m[p] for p in PARAMS},
            }

    by_batch: dict[str, list] = defaultdict(list)
    for ident, d in unmatched:
        by_batch[ident[2]].append((ident, d))
    for batch, waiting in by_batch.items():
        if len(waiting) != 1:
            continue
        spare = [l for l in mine_by_batch.get(batch, [])
                 if l["lot"] not in claimed.get(batch, set())]
        if not spare:
            continue
        ident, _d = waiting[0]
        got = _summarise(spare)
        out[ident] = {
            "qty": got["qty"], "trips": got["trips"],
            "material": got["material"],
            **{p: got[p] for p in PARAMS},
            "partial": {"lots": got["trips"], "qty": got["qty"]},
        }
    return out
