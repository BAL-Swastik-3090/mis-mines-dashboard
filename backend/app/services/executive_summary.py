"""Mines Executive Summary — the mine's daily report, on one screen.

Reproduces "Mines Daily Report": stock position, production, despatch to each
plant, and ferrochrome output, each as TD (the reported day) and MTD.

── IT COMPOSES, IT DOES NOT RE-QUERY ────────────────────────────────────────
Every block is built from the service that already owns that figure, and the
despatch block imports the banding helpers from despatch_grade rather than
copying them. A second implementation of any of these would mean two screens
quoting different numbers for the same day with nothing to say which is right —
and the one most likely to drift is despatch, where the mines filter is a
weighbridge OR a hauler name and the trips have to be de-duplicated by delivery.

── TWO AS-ON DATES, AND WHY THEY DIFFER BY A DAY ────────────────────────────
The mine's own sheet is headed "Stock Position as on 6 Oct" and "Performance as
on 5 Oct", which looks like an error and is not. Stock is counted at the START
of a day, so the snapshot dated the 6th is what the 5th's work left behind.
Performance is a completed day. The two headings describe the same day's work
from either end, so the screen keeps the offset instead of forcing one date.

    report_day = the last day that has ENDED, never later than the filter
    stock_as_on = report_day + 1   (the morning after), never past today
    MTD         = 1st of report_day's month .. report_day

This mirrors reportDay() and stockAsOn() in frontend/src/lib/prevDay.ts, which
the MIS dashboard already uses, so the Executive Summary and the sections it
summarises can never name different days.

── CELLS THAT ARE BLANK TODAY AND FILL THEMSELVES LATER ─────────────────────
Nothing here is hard-coded to None. Each of the following is an ordinary query
that currently returns nothing, so the day the data starts arriving it appears
with no code change:

    HG production       the mine is not producing HG; last ROM1 lot 26 Jan 2026
    Cr/Fe before 9 Oct  ROM1 posted Cr2O3 alone until the 9 Oct 2026 lot; from
                        there it carries Cr/Fe Ratio too, so an earlier month
                        shows a dash and this one does not
    LG Cr2O3            LG is received at LGCR, which is not inspected
    Sukinda plant Cr%   Jabamoyee files no daily composite assay

A zero would claim the mine produced none. A blank says nobody recorded it, and
those are different statements.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, NamedTuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import desilting_plan as desilt_svc
from app.services import dewatering_entry as dewatering_svc
from app.services import est_actual
import contextlib
import logging
from app.services.plan_source import plan_one, plan_rows

logger = logging.getLogger(__name__)


@contextlib.contextmanager
def _estimate_db():
    """A minehub session for the hand-entered estimate.

    WHY ITS OWN SESSION. prev_day_actual moved off balcorpdb in migration 126
    and is on Postgres now, while every other query in these three functions
    still runs on the MySQL session they are handed. Opening one here rather
    than threading a second parameter through the callers keeps the change to
    the three queries that moved.

    Yields None when the platform database cannot be reached, and the caller
    then behaves exactly as it did for a day with no estimate filed -- the
    estimate is a fallback, and a fallback that cannot be read must not take
    the page down with it.
    """
    pg = None
    try:
        from app.minehub_db import SessionLocal
        if SessionLocal is None:
            yield None
            return
        pg = SessionLocal()
        yield pg
    except Exception:                                   # noqa: BLE001
        logger.warning("minehub unavailable for the estimated actual",
                       exc_info=True)
        yield None
    finally:
        if pg is not None:
            try:
                pg.close()
            except Exception:                           # noqa: BLE001
                pass

from app.services import shifting as shifting_svc
from app.services import production as prod_svc
from app.services import stock as stock_svc
from app.services.despatch_grade import (
    COB_KEY, GRADE_BANDS, MINES_CUSTOMERS, UNASSAYED_KEY,
    _Acc, _band_of, _despatch_rows, _quality,
)
from app.services.plant_output import _totals as _plant_totals, get_plant_output
from app.services.quality_e2e import mine_assay_by_consignment
from app.services.sap_movement import PRODUCTION_QTY
from app.services.sap_source import sap_rows, sap_session

# The four rows of every grade table on the sheet, in its order.
GRADES: tuple[tuple[str, str], ...] = (
    ("HG", "HG"), ("MG", "MG"), ("LG", "LG"), ("COB", "COB"),
)

# COB IS REPORTED ON ITS OWN, AWAY FROM THE ORE GRADES. It is concentrate out
# of the beneficiation plant at 1210, not ore raised at the mine, and the two
# were sharing one Weighted Average row — a tonne of concentrate counting
# equally with a tonne of run-of-mine against a single Ach %.
#
# Splitting the table therefore MOVES the production Weighted Average: it now
# covers HG, MG and LG only. On 27 Oct 2026 the MTD total goes from 34,505.00
# to 32,860.00 MT, and COB's 1,645.00 is reported beneath it under its own
# plan. Nothing is lost and no figure is recomputed — the same rows are shown
# in two tables instead of one.
#
# Despatch keeps all four together: a despatch row is a truck leaving the
# mine, and concentrate and ore leave on the same trucks against one plan.
ORE_GRADES: tuple[str, ...] = ("HG", "MG", "LG")

# ── Block 2: where each grade's production tonnage comes from ────────────────
#
# THE SAME SOURCE AND THE SAME MOVEMENT RULE AS THE MIS DASHBOARD. Ore is
# pp_production at plant 1200 keyed on MATERIAL_NO; COB is pp_production at
# plant 1210 keyed on MATERIAL_DESC. Both sign the quantity through
# PRODUCTION_QTY, the one definition of the reversal rule, so this screen and
# the Production and COB sections cannot report different tonnages for a day.
#
# NOT from the ROM1 inspection lots. Those cover HG and MG only — LG is received
# at LGCR and never inspected — so a grade table built on inspections would be
# missing a quarter of the mine's output.
#
# NO STORAGE LOCATION OR PER-GRADE MOVEMENT TYPE. An earlier version pinned HG
# and MG to ROM1/101 and LG to LGCR/531, which matched today's postings but
# would silently drop a grade the day SAP posted it anywhere else. The material
# number is what identifies the grade; where it was put away is not part of the
# question this table asks.
#
# REVERSALS ARE NETTED by PRODUCTION_QTY, and goods issue (261/262) is excluded
# as consumption rather than netted. See sap_movement for the proof against SAP.
#
# Cross-checked: September MG from pp_production is 15,519.0 MT and the ROM1
# inspected lots for the same month total 15,519.0 MT. The tonnage and the assay
# are the same ore.
#: Overburden, keyed the way _prod_qty stores it — the last 8 characters of
#: SAP's padded MATERIAL_NO, which is how that function trims every material.
_OB_NO = "16000009"

PROD_MATERIALS: dict[str, str] = {
    "HG": "25000002",   # +52% CHROME ORE
    "MG": "25000001",   # 40-52% CHROME ORE
    "LG": "25000003",   # LOW GRADE ORE(-40%CR2O3)
}
MINE_PLANT = "1200"
COB_PLANT = "1210"
COB_MATERIAL = "CONCENTRATE WITH STD MOISTURE"
ROM_SLOC = "ROM1"       # where HG and MG ore is inspected
COB_SLOC = "COBC"       # where the concentrate is inspected

# ── ONE SCAN PER TABLE, NOT ONE PER GRADE PER PERIOD ────────────────────────
# pp_production holds 387,079 rows and is indexed on MATERIAL_DOCUMENT,
# MAT_DOC_ITEM and ORDER_NUMBER only — nothing on PLANT, MATERIAL_NO,
# STORAGE_LOCATION or POSTING_DATE. Every query against it is therefore a full
# table scan, and the first version of this service ran six of them (three
# grades x two periods) plus six more against pp_quality_inspection. That cost
# 6.8 seconds of a 13.8-second page.
#
# TD IS A SUBSET OF MTD — the same month, ending on the same day — so both
# periods come out of ONE pass with a conditional sum, and the grades come out
# of the same pass grouped by material. Six scans become one. The ore grades and
# COB share that single pass as well, because they differ only by plant.
#
# Adding an index on (PLANT, POSTING_DATE) would help far more than this and is
# the real fix; it is a change to a shared production database and is not mine
# to make.
#
# POSTING_DATE IS IN THE GROUPING, not just the CASE. It costs nothing — the
# scan is the same one, and a month of days across a handful of materials is
# a few dozen rows — and it is the only way to know WHICH DAYS SAP has posted
# at all. That set is what decides where the mine's hand-entered estimate is
# allowed to stand in; without it the service could only see a monthly total
# and could not tell a day SAP has not reached from a day the mine did not work.
_PROD_QTY_SQL = text(f"""
    -- ALIASED TO LOWERCASE. Postgres folds an unquoted PLANT to `plant` and
    -- hands the row back under that name, so r.posting_date raises
    -- AttributeError the moment this reads the feed. MySQL honours the alias
    -- too, so one spelling works on both.
    SELECT PLANT         AS plant,
           MATERIAL_NO   AS material_no,
           MATERIAL_DESC AS material_desc,
           POSTING_DATE  AS posting_date,
           COALESCE(SUM(CASE WHEN POSTING_DATE = :rd
                             THEN ({PRODUCTION_QTY}) ELSE 0 END), 0) AS td_qty,
           COALESCE(SUM({PRODUCTION_QTY}), 0)                        AS mtd_qty
    FROM pp_production
    WHERE PLANT IN (:plant, :cob_plant)
      AND POSTING_DATE BETWEEN :mf AND :rd
    GROUP BY PLANT, MATERIAL_NO, MATERIAL_DESC, POSTING_DATE
""")

# The assay of what was produced, weighted by the lot's own tonnage, for both
# periods and every material at one storage location in a single pass.
#
# ONE ROW PER CHARACTERISTIC in this table, so each characteristic is selected
# explicitly and the tonnage comes from a DISTINCT sub-select. Without the
# first, FeO (14-19) and Cr/Fe Ratio (2.25-3.45) would be averaged in as though
# they were grades; without the second, every lot would be counted once per
# characteristic it carries.
#
# The characteristic name is cased differently by location — 'CR2O3' at DY01,
# 'Cr2O3' at ROM1 and COBC — so it is matched upper-cased.
_ASSAY_SQL = text("""
    SELECT l.material AS material,
           SUM(CASE WHEN l.d = :rd THEN l.qty * c.v END) AS td_num,
           SUM(CASE WHEN l.d = :rd THEN l.qty END)       AS td_den,
           SUM(l.qty * c.v)                              AS mtd_num,
           SUM(l.qty)                                    AS mtd_den
    FROM (
        SELECT DISTINCT LOT_NUMBER, MATERIAL_NO AS material,
               QLT_START_DATE AS d, LOT_QUANTITY AS qty
          FROM pp_quality_inspection
         WHERE PLANT = :plant AND STORAGE_LOCATION = :sloc
           AND QLT_START_DATE BETWEEN :mf AND :rd
           AND LOT_QUANTITY IS NOT NULL
    ) l
    JOIN (
        -- CAST, NOT NULLIF. RESULT is a DECIMAL column on both engines, so
        -- NULLIF(RESULT,'') never meant what it looks like: MySQL coerces the
        -- '' to 0 and the expression quietly becomes NULLIF(RESULT, 0),
        -- discarding any genuine zero reading. Postgres will not coerce at all
        -- and fails outright with `invalid input syntax for type numeric: ""`,
        -- which is how this was found when the read moved to the feed.
        -- Checked before changing it: there are no RESULT = 0 rows at ROM1 or
        -- COBC, so this corrects the expression without moving any number.
        SELECT LOT_NUMBER, MAX(CAST(RESULT AS DECIMAL(16,6))) AS v
          FROM pp_quality_inspection
         WHERE PLANT = :plant AND STORAGE_LOCATION = :sloc
           AND UPPER(SHORT_TEXT_INS_CHAR) = :char
           AND QLT_START_DATE BETWEEN :mf AND :rd
         GROUP BY LOT_NUMBER
    ) c ON c.LOT_NUMBER = l.LOT_NUMBER
    GROUP BY l.material
""")


def _f(v) -> float | None:
    return None if v is None else float(v)


def _r(v, places: int = 2) -> float | None:
    return None if v is None else round(float(v), places)


# -- Block 2 -----------------------------------------------------------------
def _assay(db, plant: str, sloc: str, char: str, mf: date, rd: date) -> dict:
    """{material: (td, mtd)} for one characteristic at one storage location.

    Read from the SAP OData feed. This runs FOUR TIMES per Executive Summary
    -- Cr2O3 and Cr/Fe, at the mine and at COB -- and against balcorpdb each
    pass took about 700 ms, so these four queries alone were 2.8 of the page's
    4.6 seconds. The feed holds 424,596 quality rows against MySQL's 313,324
    and indexes the date, so it is both faster and more complete.
    """
    out: dict[str, tuple[float | None, float | None]] = {}
    with sap_session(db) as sap:
        rows = sap.execute(_ASSAY_SQL, {"plant": plant, "sloc": sloc,
                                        "char": char, "mf": mf, "rd": rd}).all()
    for r in rows:
        out[str(r.material)[-8:]] = (
            float(r.td_num) / float(r.td_den) if r.td_den else None,
            float(r.mtd_num) / float(r.mtd_den) if r.mtd_den else None,
        )
    return out


class _Qty(NamedTuple):
    """One pass of pp_production, read four ways."""
    ore:      dict[str, tuple[float, float]]   # material -> (td, mtd)
    cob:      tuple[float, float]
    # ONE SET PER MATERIAL, AND A SETTLEMENT WINDOW BEHIND IT.
    # This was a single "any posting at plant 1200 closes the day" set. That
    # read a day SAP had answered with ore alone as having answered for
    # overburden too, so the overburden row went to nought while the mine had
    # recorded real work -- 8, 9 and 10 December 2026 lost 1,950, 1,680 and
    # 2,118 CuM that way.
    #
    # Asking per material on its own would re-open what the single set was
    # written to stop: on 16 November 2026 SAP posted overburden and no ore,
    # and a month later still shows none, so a bare per-material rule would
    # stand the mine's typed 242 MT in for ever. est_actual.SETTLE_DAYS is
    # what makes it safe -- inside the window SAP may still be posting, past
    # it SAP's silence is the answer. See the long note there for the
    # measurement that chose the number.
    ore_days: set[date]    # days SAP has posted ORE for (plant 1200)
    ob_days: set[date]     # days SAP has posted OVERBURDEN for (plant 1200)
    cob_days: set[date]    # days SAP has posted CONCENTRATE for (plant 1210)


def _prod_qty(db: Session, mf: date, rd: date) -> _Qty:
    """The one pp_production scan, as (by material at the mine, COB concentrate).

    Lifted out of _production_both so the overburden figure can be read from
    the SAME pass instead of a second one. OB is already in this result — the
    query groups every material at plant 1200 — and fetching it again through
    production.get_mtd_totals cost 9.3 seconds, 45% of the page, for rows that
    were sitting here unused.
    """
    ore: dict[str, tuple[float, float]] = {}
    cob_qty = (0.0, 0.0)
    ore_days: set[date] = set()
    ob_days: set[date] = set()
    cob_days: set[date] = set()
    # pp_production, from the feed. balcorpdb has no index on POSTING_DATE and
    # this is the one scan the whole page's tonnage comes from.
    with sap_session(db) as sap:
        qty_rows = sap.execute(_PROD_QTY_SQL,
                               {"plant": MINE_PLANT, "cob_plant": COB_PLANT,
                                "mf": mf, "rd": rd}).all()
    for r in qty_rows:
        td, mtd = float(r.td_qty or 0), float(r.mtd_qty or 0)
        day = r.posting_date
        if str(r.plant) == COB_PLANT:
            # COB is identified by description, not material number -- the mine
            # never asked SAP for a material split, and the plant also posts
            # tailings against this plant.
            if str(r.material_desc or "") == COB_MATERIAL:
                cob_qty = (cob_qty[0] + td, cob_qty[1] + mtd)
                cob_days.add(day)
        else:
            k = str(r.material_no)[-8:]
            prev = ore.get(k, (0.0, 0.0))
            ore[k] = (prev[0] + td, prev[1] + mtd)
            # PRESENCE OF A ROW FOR THIS MATERIAL, not a non-zero value: SAP
            # answering with nought is still SAP answering. Built from the
            # scan already running, so the split costs nothing.
            (ob_days if k == _OB_NO else ore_days).add(day)
            # A LATE POSTING STILL CORRECTS ITSELF. Nothing here is stored --
            # every read re-scans pp_production -- so the moment a missing row
            # lands, it is simply part of the answer.
    return _Qty(ore, cob_qty, ore_days, ob_days, cob_days)


def _production_both(db: Session, mf: date, rd: date,
                     qty: tuple | None = None) -> dict[str, list[dict]]:
    """Mines production by grade for TD and MTD, from one pass per table."""
    q = qty if qty is not None else _prod_qty(db, mf, rd)
    ore, cob_qty = q.ore, q.cob

    # BOTH characteristics are asked for at BOTH locations, and each row shows
    # whatever the lab actually filed for the lots in its window.
    #
    # ROM1 DID NOT ALWAYS CARRY CR/FE. The ore inspection posted Cr2O3 alone
    # until 9 Oct 2026; from that lot on it carries Cr/Fe Ratio, FeO and
    # Moisture as well. Hard-coding the ore rows to None -- which is what this
    # service did -- was right on the day it was written and wrong a week later,
    # and it would have gone on printing a dash over a figure the lab was
    # filing. Nothing here decides in advance what a location reports.
    ore_cr = _assay(db, MINE_PLANT, ROM_SLOC, "CR2O3", mf, rd)
    ore_fe = _assay(db, MINE_PLANT, ROM_SLOC, "CR/FE RATIO", mf, rd)
    cob_cr = _assay(db, COB_PLANT, COB_SLOC, "CR2O3", mf, rd)
    cob_fe = _assay(db, COB_PLANT, COB_SLOC, "CR/FE RATIO", mf, rd)

    def one(d: dict) -> tuple[float | None, float | None]:
        """COBC inspects concentrate and nothing else, so there is one entry.

        If a second material ever appears there the location has stopped being
        concentrate-only; averaging the two would hide that, so report nothing
        rather than a figure that is quietly about something else.
        """
        return list(d.values())[0] if len(d) == 1 else (None, None)

    # The ore estimate, spread by the day's plan. Computed once, before the
    # loop, because the fallback needs the month's SAP mix across all grades.
    sap_mix = {g: ore.get(PROD_MATERIALS[g], (0.0, 0.0))[1]
               for g in ("HG", "MG", "LG")}
    split, est_days, split_basis = _ore_split(db, mf, rd, q.ore_days, sap_mix)
    gplan = _grade_plan(db, mf, rd)

    out: dict[str, list[dict]] = {"td": [], "mtd": []}
    for key, label in GRADES:
        if key == "COB":
            cr = one(cob_cr)
            fe = one(cob_fe)
            # COB is one material, not a grade split, so the estimate can stand
            # in on this row itself. The ore grades cannot — see below.
            c_td, c_mtd, _ = _estimates(db, mf, rd, q.cob_days, "COB")
            for i, (per, est) in enumerate(zip(("td", "mtd"), (c_td, c_mtd))):
                pl = gplan[per].get(key, 0.0)
                out[per].append({"grade": key, "label": label,
                                 "plan": _r(pl) or None,
                                 "qty": _r(cob_qty[i] + est),
                                 "ach_pct": prod_svc._pct(cob_qty[i] + est, pl),
                                 "cr2o3": _r(cr[i], 3), "crfe": _r(fe[i], 3),
                                 "source": _source(cob_qty[i], est),
                                 "manual_qty": _r(est) or None})
            continue

        qg = ore.get(PROD_MATERIALS[key], (0.0, 0.0))
        # LGCR is not an inspection location, so LG has no entry in either of
        # these -- which is the honest answer, not a zero. Nor is a Cr/Fe
        # weighted over the lots that carry it the same as one weighted over
        # every lot: _assay divides by its own denominator, so a month that is
        # half assayed reports the half that was measured rather than diluting
        # it with tonnage nobody tested.
        a = ore_cr.get(PROD_MATERIALS[key], (None, None))
        f = ore_fe.get(PROD_MATERIALS[key], (None, None))
        # The mine's own ore figure for days SAP has not posted, spread across
        # the grades by that day's plan -- see _ore_split. Added INTO the grade
        # row rather than shown beside it, which is what the mine asked for:
        # the row is the day's production, however it is known.
        est_g = split.get(key, (0.0, 0.0))
        for i, per in enumerate(("td", "mtd")):
            pl = gplan[per].get(key, 0.0)
            out[per].append({
                "grade": key, "label": label,
                "plan": _r(pl) or None,
                "qty": _r(qg[i] + est_g[i]),
                "ach_pct": prod_svc._pct(qg[i] + est_g[i], pl),
                # NO ASSAY ON THE ESTIMATED PART. The Cr2O3 and Cr/Fe shown are
                # weighted over the lots the lab actually filed, so they
                # describe the SAP tonnage and nothing else; the estimate adds
                # tonnes, never grade.
                "cr2o3": _r(a[i], 3),
                "crfe": _r(f[i], 3),
                "source": _source(qg[i], est_g[i]),
                "manual_qty": _r(est_g[i]) or None,
                "est_days": est_days if est_g[i] else None,
            })

    # The ore estimate no longer gets a row of its own: the mine asked for the
    # grade rows themselves to fill, so _ore_split spreads it across them
    # above. Where a day has no basis to split by -- no plan grades and no SAP
    # mix -- its tonnage is simply not shown, which is reported rather than
    # guessed at; split_basis says which basis was used.
    return out


# -- Blocks 3 and 4 ----------------------------------------------------------
#
# WHICH PLAN COLUMNS BELONG TO WHICH CUSTOMER. mines_despatch_plan splits every
# grade three ways -- Bal_*, Suk_* and Tot_*, where Tot_ = Bal_ + Suk_ -- while
# this table is keyed by SAP's CUSTOMERNO. despatch_grade already labels
# JABAMOYEE as "Sukinda Plant", and October bears the mapping out:
#
#   BAL        actual 21,422.54   plan Bal_ 21,757.47
#   JABAMOYEE  actual  3,076.34   plan Suk_  2,884.26
#   Sukinda COB: planned 0.00, shipped 0.00
#
# The Grade-wise Despatch section reads Tot_* because it does not split by
# customer. Both are the same table read at different grain, so the two
# sections' plan totals still reconcile.
_PLAN_PREFIX = {"BAL": "Bal", "JABAMOYEE": "Suk"}

# CrFe and Lump are carried in the plan table and have no counterpart among the
# assay bands, so they are left out here exactly as despatch_grade leaves them
# out of its band comparison. They are zero in every row of the table today.
_PLAN_GRADES: tuple[str, ...] = ("HG", "MG", "LG", "COB")


def _despatch_plan(db: Session, mf: date,
                   rd: date) -> dict[str, dict[str, dict[str, float]]]:
    """Planned despatch per customer per grade, for TD and MTD.

    A MONTH WITH NO PLAN ROWS IS NOT A PLAN OF ZERO. June 2026 has none at all
    while April, May and July through October do. Where the table is silent
    this returns nothing for that grade and the row prints no plan, rather than
    claiming the mine planned to ship nought and then shipped 20,464 MT.
    """
    # THE ALIASES ARE QUOTED, and must stay quoted. They are mixed case --
    # td_Bal_HG -- and the row is read back by that exact name below. MySQL
    # preserved it; Postgres folds an UNQUOTED alias to lower case, so after
    # the plan moved in migration 127 the lookup raised
    # "Could not locate column in row for column 'td_Bal_HG'" and took the
    # whole Executive Summary down with it. Quoting keeps the name the code
    # already expects, rather than lower-casing it here and in the reader.
    cols = ", ".join(
        f"COALESCE(SUM(CASE WHEN Plan_date = :rd THEN {p}_{g}_Qty END), 0)"
        f' AS "td_{p}_{g}",'
        f' COALESCE(SUM({p}_{g}_Qty), 0) AS "mtd_{p}_{g}"'
        for p in _PLAN_PREFIX.values() for g in _PLAN_GRADES)
    r = plan_one(text(f"""
        SELECT {cols}, COUNT(*) AS n
        FROM   minehub.despatch_plan
        WHERE  Plan_date BETWEEN :mf AND :rd
    """), {"mf": mf, "rd": rd})

    out = {p: {c: {} for c in MINES_CUSTOMERS} for p in ("td", "mtd")}
    if not r or not r.n:
        return out
    m = r._mapping
    for cust, pre in _PLAN_PREFIX.items():
        for per in ("td", "mtd"):
            for g in _PLAN_GRADES:
                out[per][cust][g] = float(m[f"{per}_{pre}_{g}"] or 0.0)
    return out


def _despatch_both(db: Session, mf: date, rd: date) -> dict[str, dict[str, list[dict]]]:
    """Despatch by grade and receiving plant, for TD and MTD, from one fetch.

    Uses despatch_grade's own helpers -- the same trip filter, the same band
    boundaries -- and takes the assay itself from the End-to-End Quality
    service, so this table and that screen cannot disagree. What is added is the
    split by customer WITH the assay: despatch_grade keeps per-customer tonnage
    but weights Cr2O3 across a customer's whole despatch, and the sheet wants it
    per grade within each plant.

    THE ASSAY IS KEYED BY CONSIGNMENT -- destination, despatch date and batch --
    NOT BY (PO, BATCH). The old key had no date in it, so a stack that shipped
    over several days wore one blended figure on every one of them, and that
    figure moved each time a later truck was assayed: 29 October read 1.92 on
    the day, 1.99 the next morning and 1.97 after that, without a single
    29 October truck changing. 62% of October's tonnage shipped on multi-day
    stacks, so this was the ordinary case rather than an edge.

    NO ASSAY MEANS NO FIGURE. The tier-2 fallback that borrowed the PO's average
    from other batches is gone. Tonnage the lab has not filed for sits in the
    Unassayed row and fills in by itself, which is what the quality screen has
    always done -- a borrowed figure printed beside measured ones is
    indistinguishable from a lab result.

    TRIPS ARE FETCHED ONCE, for the MTD window, and TD is the subset whose gate
    date is the report day.
    """
    trips = _despatch_rows(db, mf, rd)
    pos = sorted({t.po for t in trips if t.po})
    # _quality() is still read, but only for which POs are COB concentrate.
    *_unused, po_is_cob = _quality(db, pos)
    assay = mine_assay_by_consignment(db, mf, rd)

    def fresh() -> dict[str, dict[str, _Acc]]:
        a = {c: {k: _Acc() for k, *_ in GRADE_BANDS} for c in MINES_CUSTOMERS}
        for c in a:
            a[c][COB_KEY] = _Acc()
            a[c][UNASSAYED_KEY] = _Acc()
        return a

    acc = {"td": fresh(), "mtd": fresh()}
    for t in trips:
        if t.customer not in acc["mtd"]:
            continue
        # THE CONSIGNMENT, not the stack: this destination, this gate date,
        # this batch. Absent means the lab has not filed, or the quantity does
        # not identify one group on the batch -- either way the trip carries no
        # assay and lands in the Unassayed row.
        q = assay.get((t.customer, t.dt, (t.batch or "").strip()))
        cr = q["cr2o3"] if q else None
        fe = q["cr_fe"] if q else None
        band = COB_KEY if (po_is_cob.get(t.po, False) and cr is not None) else _band_of(cr)
        wt = float(t.wt or 0)
        acc["mtd"][t.customer][band].add(wt, cr, fe)
        if t.dt == rd:
            acc["td"][t.customer][band].add(wt, cr, fe)

    plan = _despatch_plan(db, mf, rd)

    out: dict[str, dict[str, list[dict]]] = {}
    for per, bycust in acc.items():
        out[per] = {}
        for cust, bands in bycust.items():
            pl = plan[per].get(cust, {})
            rows = [{"grade": k, "label": lbl,
                     "plan": _r(pl.get(k)) or None,
                     "ach_pct": prod_svc._pct((bands.get(k) or _Acc()).tonnage,
                                              pl.get(k) or 0.0),
                     "qty": _r((bands.get(k) or _Acc()).tonnage),
                     "cr2o3": (bands.get(k) or _Acc()).cr,
                     "crfe": (bands.get(k) or _Acc()).fe,
                     # Share of this row's graded tonnage that was borrowed
                     # rather than tested, and the tonnage itself. BOTH, because
                     # the share's denominator is the row's ASSAYED tonnage, not
                     # its total -- so the Weighted Average row cannot recover
                     # the tonnage from the percentage and must sum it directly.
                     "estimated_pct": (bands.get(k) or _Acc()).estimated_pct or None,
                     "estimated_qty": _r((bands.get(k) or _Acc()).est_tonnage) or None}
                    for k, lbl in GRADES]
            # UNASSAYED IS A ROW, NOT A ROUNDING. Tonnage that left with no
            # assay yet has no grade to sit in, and folding it into one would
            # move real tonnes into a band they were never measured for.
            u = bands[UNASSAYED_KEY]
            if u.tonnage > 0:
                # NO PLAN ON THIS ROW, and not because none was made: the plan
                # is written per grade, and this tonnage has no grade yet. Its
                # plan is already counted in whichever band it lands in once
                # the lab files, so giving it one here would count it twice.
                rows.append({"grade": "UNASSAYED", "label": "Not yet assayed",
                             "plan": None, "ach_pct": None,
                             "qty": _r(u.tonnage), "cr2o3": None, "crfe": None,
                             "estimated_pct": None, "estimated_qty": None})
            out[per][cust] = rows
    return out


# -- Block 5 -----------------------------------------------------------------
def _plant_both(db: Session, mf: date, rd: date) -> dict[str, list[dict]]:
    """Ferrochrome per plant for TD and MTD, from one call to plant_output.

    That service already weights Cr by tonnage and reports how much of the
    tonnage the average covers, so its own _totals is reused rather than the
    rows being re-summed here -- a second summation is a second chance to weight
    it differently. TD is the subset of its rows dated the report day.
    """
    data = get_plant_output(db, mf, rd)
    rows_all = data.get("rows", [])
    iso = rd.isoformat()
    subsets = {"mtd": rows_all, "td": [r for r in rows_all if r["date"] == iso]}

    out: dict[str, list[dict]] = {}
    for per, rows in subsets.items():
        out[per] = []
        for p in data.get("plants", []):
            t = _plant_totals([r for r in rows if r["plant"] == p["key"]]) or {}
            out[per].append({
                "plant": p["label"],
                "qty": _r(t.get("yield_t") or 0),
                # Jabamoyee files no daily composite, so this is None there
                # today. It is the service's own figure, so it appears the
                # moment they start filing one.
                "cr": _r(t.get("cr"), 3),
                "cr_covered_pct": t.get("cr_covered_pct"),
            })
    return out


def _weighted(rows: list[dict], qty_key: str = "qty") -> dict:
    """The sheet's Weighted Average row: SUMPRODUCT / SUM, never a mean."""
    tot = sum((r.get(qty_key) or 0) for r in rows)
    def w(field: str):
        num = sum((r.get(qty_key) or 0) * r[field] for r in rows if r.get(field) is not None)
        den = sum((r.get(qty_key) or 0) for r in rows if r.get(field) is not None)
        return round(num / den, 3) if den else None

    # Estimated tonnage is SUMMED from the rows and its share taken against the
    # tonnage that carries a grade -- the same denominator each row used, so the
    # total agrees with its own lines instead of being a fourth kind of average.
    est = sum((r.get("estimated_qty") or 0) for r in rows)
    graded = sum((r.get(qty_key) or 0) for r in rows if r.get("cr2o3") is not None)

    # MANUAL TONNAGE IS A SEPARATE IDEA FROM A BORROWED ASSAY, and keeping them
    # in one key would have been the cheap mistake here. `estimated_qty` means
    # "this grade came from the purchase order's average because the lab has
    # not filed yet" and drives the amber footnote about assays; `manual_qty`
    # means "SAP has not posted this day, so the mine's own figure is standing
    # in". A row can carry both, and they must never be added together.
    manual = sum((r.get("manual_qty") or 0) for r in rows)

    # Plan SUMMED from the rows and achievement taken once on the totals, not
    # averaged across them: a grade planned at 100 MT and missed counts for its
    # tonnage, not equally with one planned at 20,000.
    plan = sum((r.get("plan") or 0) for r in rows)
    return {"qty": _r(tot), "cr2o3": w("cr2o3"), "crfe": w("crfe"), "cr": w("cr"),
            "plan": _r(plan) or None,
            "ach_pct": prod_svc._pct(tot, plan),
            "manual_qty": _r(manual) or None,
            "source": _source(tot - manual, manual),
            "estimated_qty": _r(est) or None,
            "estimated_pct": round(est / graded * 100, 1) if (graded and est) else None}


#: How the shifting materials are LAID OUT on this card -- (row key, row
#: label, the material codes summed into it).
#:
#: THE MINE STILL FILES THREE, THIS CARD SHOWS TWO. LG and Rehandling are both
#: material moved around the pit rather than separate activities, and the mine
#: asked for them on one line here. shifting_svc.MATERIALS is deliberately
#: NOT changed: it is what the entry form offers, what the uploaded sheet is
#: matched against, and what the two minehub tables store. Merging there would
#: quietly take a column away from the mine's own sheet, which is a different
#: change from the one that was asked for -- and an irreversible one, because
#: nothing would then record which half of the total was which.
#:
#: The label names both, rather than keeping LG's alone. The merged figure is
#: bigger than LG Shifting and a row called "LG Shifting" carrying it would be
#: read as LG, on a page whose whole job is reporting against plan.
SHIFT_MERGED_LABEL = "LG Shifting & Rehandling"

_SHIFT_DISPLAY: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("shift_lg", SHIFT_MERGED_LABEL,
     (shifting_svc.LG, shifting_svc.REHANDLING)),
    ("shift_tailings", shifting_svc.LABELS[shifting_svc.TAILINGS],
     (shifting_svc.TAILINGS,)),
)


#: Where a figure on this page came from. The chip the screen prints.
SRC_SAP, SRC_MANUAL, SRC_MIXED = "sap", "manual", "mixed"


#: How far back to look for a figure that has just changed hands. Long enough
#: that a Monday morning still carries Friday's arrival, short enough that the
#: bell does not become a list nobody reads.
SAP_ARRIVAL_DAYS = 3

#: What the mine enters, and the SAP material it is eventually replaced by.
_ARRIVAL_MATERIALS = (
    ("ORE", "Ore", "MT"),
    ("OB", "Overburden", "CuM"),
    ("COB", "COB concentrate", "MT"),
)


def sap_arrivals(db: Session, today: date,
                 days: int = SAP_ARRIVAL_DAYS) -> list[dict]:
    """Days whose figure has just stopped being the mine's and started being SAP's.

    The Executive Summary shows the mine's hand-entered figure until SAP posts,
    then shows SAP's instead — silently, because the table carries no
    provenance any more. Silent is right on the page and wrong everywhere
    else: the number somebody quoted in the morning meeting changes under them
    with nothing to say it did. This is what tells them.

    NOTHING IS STORED TO WORK THIS OUT. The estimate stays in
    minehub.prev_day_actual after SAP posts, so "what it was" and "what it is"
    are both still on disk and the transition is simply the two being present
    for the same day. No new table, no flag to set, nothing to go stale, and
    it reads the same whoever asks and whenever.

    Only days inside the window are reported, so an arrival ages off the bell
    by itself rather than needing to be cleared.
    """
    frm = today - timedelta(days=days)

    est: dict[tuple[date, str], float] = {}
    with _estimate_db() as pg:
        if pg is None:
            return []
        for r in pg.execute(text("""
                SELECT data_date AS d, material AS m, est_actual AS q
                FROM minehub.prev_day_actual
                WHERE data_date BETWEEN :f AND :t
                  AND material IN ('ORE', 'OB', 'COB')
            """), {"f": frm, "t": today}):
            est[(r.d, str(r.m))] = float(r.q or 0)
    if not est:
        return []

    # What SAP now holds for those same days. One scan, both plants, grouped by
    # day — the ore grades are summed back together because the mine entered
    # one ore figure and the comparison has to be like for like.
    sap: dict[tuple[date, str], float] = {}
    for r in sap_rows(db, text(f"""
            SELECT POSTING_DATE AS d,
                   SUM(CASE WHEN PLANT = :mine AND MATERIAL_NO IN
                            (:hg, :mg, :lg) THEN ({PRODUCTION_QTY}) ELSE 0 END) AS ore,
                   SUM(CASE WHEN PLANT = :mine AND MATERIAL_NO = :ob
                            THEN ({PRODUCTION_QTY}) ELSE 0 END) AS ob,
                   SUM(CASE WHEN PLANT = :cob_plant AND MATERIAL_DESC = :cob
                            THEN ({PRODUCTION_QTY}) ELSE 0 END) AS cob
            FROM pp_production
            WHERE PLANT IN (:mine, :cob_plant)
              AND POSTING_DATE BETWEEN :f AND :t
            GROUP BY POSTING_DATE
        """), {"mine": MINE_PLANT, "cob_plant": COB_PLANT,
               "hg": f"0000000000{PROD_MATERIALS['HG']}",
               "mg": f"0000000000{PROD_MATERIALS['MG']}",
               "lg": f"0000000000{PROD_MATERIALS['LG']}",
               "ob": f"0000000000{_OB_NO}", "cob": COB_MATERIAL,
               "f": frm, "t": today}):
        for key, val in (("ORE", r.ore), ("OB", r.ob), ("COB", r.cob)):
            # PRESENCE of a posting, not a non-zero value — the same test the
            # page uses to decide the estimate should stand down.
            if val is not None:
                sap[(r.d, key)] = float(val or 0)

    out = []
    for (day, mat), was in sorted(est.items()):
        now = sap.get((day, mat))
        if now is None:
            continue                      # SAP still silent — nothing changed
        # SAP agreeing with the entry to the kilo is not news. The screen shows
        # the same number it showed yesterday, so there is nothing to tell
        # anyone, and saying "70 -> 70" three times a day is how a bell gets
        # ignored. It happens often: the mine's COB and OB figures come off the
        # same shift sheet SAP is later posted from.
        if abs(now - was) < 0.005:
            continue
        label, unit = next((l, u) for m, l, u in _ARRIVAL_MATERIALS if m == mat)
        out.append({
            "day": day, "material": mat, "label": label, "unit": unit,
            "was": round(was, 2), "now": round(now, 2),
            "delta": round(now - was, 2),
        })
    return out


def _grade_plan(db: Session, mf: date, rd: date) -> dict[str, dict[str, float]]:
    """The planned tonnage per grade, TD and MTD.

    TWO TABLES, because the mine plans them separately: HG/MG/LG come from
    mines_daily_excavation_plan (per shift x location x face, so SUMmed, and
    its grade columns add back to its own ORE_QTY exactly), and COB from
    mines_cobp_plan's Concentrate_qty. These are the same two sources the MIS
    plan-vs-actual charts use, so the two screens plan against one target.

    Both periods out of one pass each, by the conditional-sum trick used
    throughout this service. Neither table is large.
    """
    out = {"td": {}, "mtd": {}}

    r = plan_one(text("""
        SELECT COALESCE(SUM(CASE WHEN Prod_date = :rd THEN HG_QTY END), 0) hg_td,
               COALESCE(SUM(CASE WHEN Prod_date = :rd THEN MG_QTY END), 0) mg_td,
               COALESCE(SUM(CASE WHEN Prod_date = :rd THEN LG_QTY END), 0) lg_td,
               COALESCE(SUM(HG_QTY), 0) hg, COALESCE(SUM(MG_QTY), 0) mg,
               COALESCE(SUM(LG_QTY), 0) lg
        FROM minehub.excavation_plan
        WHERE Prod_date BETWEEN :mf AND :rd
    """), {"mf": mf, "rd": rd})
    for g, td, mtd in (("HG", r.hg_td, r.hg), ("MG", r.mg_td, r.mg),
                       ("LG", r.lg_td, r.lg)):
        out["td"][g] = _f(td) or 0.0
        out["mtd"][g] = _f(mtd) or 0.0

    c = plan_one(text("""
        SELECT COALESCE(SUM(CASE WHEN Plan_date = :rd
                                 THEN Concentrate_qty END), 0) AS td,
               COALESCE(SUM(Concentrate_qty), 0)               AS mtd
        FROM minehub.cobp_plan
        WHERE Plan_date BETWEEN :mf AND :rd
    """), {"mf": mf, "rd": rd})
    out["td"]["COB"] = _f(c.td) or 0.0
    out["mtd"]["COB"] = _f(c.mtd) or 0.0
    return out


def _ore_split(db: Session, mf: date, rd: date, covered: set[date],
               fallback_mix: dict[str, float]
               ) -> tuple[dict[str, tuple[float, float]], int, str]:
    """The ore estimate, spread across HG / MG / LG so the grade rows can fill.

    THE ESTIMATE HAS NO GRADE SPLIT OF ITS OWN. prev_day_actual stores
    one ORE figure per day, full stop. The mine wants the grade rows filled
    rather than a separate line, so the split has to come from somewhere, and
    there is exactly one dated, per-day statement of which grades were being
    worked: THAT DAY'S OWN EXCAVATION PLAN, which carries HG_QTY, MG_QTY and
    LG_QTY. The plan's ore total is ignored -- only its ratio is used, applied
    to the figure the mine actually entered.

    It is a derived split and the rows say so. The plan ran 65.7% MG / 34.3% LG
    over October while SAP posted 81.5% / 18.5%, so the shape is right and the
    proportions are approximate; this is a figure for a morning meeting that
    SAP replaces within a day or two, not a measurement.

    FALLS BACK to the month's SAP actual mix where a day's plan carries no
    grade quantities, and reports which basis it used so the screen can say.
    Returns ({grade: (td, mtd)}, days_filled, basis).
    """
    with _estimate_db() as pg:
        if pg is None:
            return {}, 0, ""
        est = pg.execute(text("""
            SELECT data_date AS d, est_actual AS q FROM minehub.prev_day_actual
            WHERE material = 'ORE' AND data_date BETWEEN :mf AND :rd
        """), {"mf": mf, "rd": rd}).fetchall()
    # Settled days are excluded on the same rule as _estimates -- the grade
    # split must stand in for exactly the days the total does, or the grades
    # stop adding up to it.
    pending = [(r.d, float(r.q or 0)) for r in est
               if r.d not in covered and float(r.q or 0)
               and not est_actual.is_settled(r.d)]
    if not pending:
        return {}, 0, ""

    plan: dict[date, dict[str, float]] = {}
    for r in plan_rows(text("""
            SELECT Prod_date AS d,
                   COALESCE(SUM(HG_QTY), 0) AS hg,
                   COALESCE(SUM(MG_QTY), 0) AS mg,
                   COALESCE(SUM(LG_QTY), 0) AS lg
            FROM minehub.excavation_plan
            WHERE Prod_date BETWEEN :mf AND :rd
            GROUP BY Prod_date
        """), {"mf": mf, "rd": rd}):
        plan[r.d] = {"HG": float(r.hg or 0), "MG": float(r.mg or 0),
                     "LG": float(r.lg or 0)}

    out: dict[str, tuple[float, float]] = {}
    basis = ""
    for day, qty in pending:
        shares = plan.get(day, {})
        if sum(shares.values()) <= 0:
            # No grade split planned for that day. The month's SAP mix is the
            # only other dated basis; where even that is empty the day is left
            # unallocated and the caller reports it rather than guessing.
            shares = fallback_mix
            basis = basis or "sap-mix"
        else:
            basis = basis or "plan"
        total = sum(shares.values())
        if total <= 0:
            continue
        for g, part in shares.items():
            if not part:
                continue
            add = qty * part / total
            td, mtd = out.get(g, (0.0, 0.0))
            out[g] = (td + (add if day == rd else 0.0), mtd + add)
    return out, len(pending), basis


def _estimates(db: Session, mf: date, rd: date,
               covered: set[date], material: str,
               settle: bool = True) -> tuple[float, float, int]:
    """The mine's own figure for the days SAP has not posted yet.

    WHY THIS EXISTS. SAP's goods movements land a day or more after the fact —
    routers/prev_day_actual.py records the morning of 24 September, when the
    23rd still read zero ore against a plan of 207 MT. The mine already types
    yesterday's real figure into the MIS variance form before that meeting, so
    the number exists; it was simply never shown on this page, which meant the
    management review opened on a production row of 0.00 for the day everyone
    had just finished discussing.

    ONLY WHERE SAP IS SILENT. `covered` is the set of days SAP has posted, so a
    day it has answered for is never second-guessed by a hand-typed figure —
    the estimate stands in, it does not compete. Over 23 September to 25
    October the two differ by 26% on average and by as much as 65% on a single
    day, which is exactly why the estimate must give way the moment SAP speaks
    rather than being blended with it.

    `settle` CLOSES A DAY THE FEED HAS HAD LONG ENOUGH FOR -- see
    est_actual.SETTLE_DAYS. It is right for anything SAP posts, because SAP
    arrives late and then settles, so an unfilled day eventually means nought
    rather than "not yet". IT IS WRONG FOR DE-SILTING, and that caller passes
    False: the IMOS feed stopped filing Variant 4 after 4 November 2026 and
    nothing has replaced it, so the mine's own entry is not standing in until
    the feed catches up -- it IS the record, permanently. Settling those days
    deleted them: the month to 10 December fell from 1,840 CuM to 1,388 and
    November from 2,986 to 386, which is how this parameter came to exist.

    Returns (td, mtd, days_filled).
    """
    with _estimate_db() as pg:
        if pg is None:
            return 0.0, 0.0, 0
        rows = pg.execute(text("""
            SELECT data_date AS d, est_actual AS q
            FROM minehub.prev_day_actual
            WHERE material = :m AND data_date BETWEEN :mf AND :rd
        """), {"m": material, "mf": mf, "rd": rd}).fetchall()

    td = mtd = 0.0
    filled = 0
    for r in rows:
        if r.d in covered:
            continue                      # SAP has spoken for this day
        if settle and est_actual.is_settled(r.d):
            # SAP HAS HAD LONG ENOUGH; its silence is now the answer. Without
            # this, a day SAP never posted is estimated for ever: 16 November
            # 2026 has carried no ore row for a month, and the mine's typed
            # 242 MT would have stood in on every future read of November with
            # nothing able to replace it. See est_actual.SETTLE_DAYS.
            continue
        q = float(r.q or 0)
        mtd += q
        filled += 1
        if r.d == rd:
            td = q
    return td, mtd, filled


def _source(sap_qty: float, est_qty: float) -> str:
    """Which label a figure earns. Recomputed every request, so it follows the
    data: the moment SAP posts a day, that day stops being counted as manual
    and the chip changes with no intervention."""
    if est_qty and sap_qty:
        return SRC_MIXED
    if est_qty:
        return SRC_MANUAL
    return SRC_SAP


def _excavation(db: Session, mf: date, rd: date,
                ob_actual: tuple[float, float],
                ob_days: set[date]) -> dict[str, list[dict]]:
    """Overburden and De-Silting, plan against actual, TD and MTD.

    THE SAME FIGURES THE MIS DASHBOARD REPORTS, and a test asserts that against
    production.get_mtd_totals and get_desilt_actual on every change. It does not
    CALL those functions: each re-scans pp_production, and doing it twice more
    added 9.3 seconds to a 20.7-second page for a number this service had
    already fetched. `ob_actual` is (td, mtd) lifted out of the single scan in
    _prod_qty, where overburden sits beside the ore grades at plant 1200.

    DE-SILTING NOW HAS A PLAN, FROM A DIFFERENT DATABASE. The mine uploads it
    month by month into minehub.desilting_plan on Postgres, while everything
    else on this page is MySQL, so the two CANNOT be joined in SQL — the plan
    comes back as a {date: CuM} map and is summed here in Python.

    A MONTH NOBODY HAS UPLOADED STILL READS NO PLAN, and so does a Postgres
    that cannot be reached: desilting_plan.plan_for never raises and returns an
    empty map, which lands on exactly the blank this page showed before the
    upload existed. That is the honest answer to "what was the target" when the
    table holding it is unavailable, and it keeps a cold Postgres from taking
    down a page that is otherwise entirely MySQL. Inventing a target, or
    reusing the OB plan, would still be worse than a blank.

    OB is CuM, not MT. The ore tables above it are tonnes, so the unit travels
    with the row rather than sitting in a column heading somewhere.
    """
    ob_td, ob_mtd = ob_actual

    # The mine's own OB figure for days SAP has not posted OVERBURDEN for --
    # overburden's own set, not the mine's. A day SAP answered with ore alone
    # says nothing about whether overburden has been entered: they are separate
    # postings made at separate times, and reading ore's arrival as overburden's
    # cost 8, 9 and 10 December 2026 their 1,950, 1,680 and 2,118 CuM.
    # est_actual.SETTLE_DAYS stops a day SAP has finished with being filled for
    # ever; see the note there. Overburden is one material with no grade split,
    # so it needs no apportioning and the entered figure goes straight on.
    e_td, e_mtd, ob_est_days = _estimates(db, mf, rd, ob_days, "OB")
    ob_td += e_td
    ob_mtd += e_mtd

    # Both periods out of one pass each, the same conditional-sum trick the
    # production query above uses. These two tables are small — the plan is one
    # row per shift x location x face, de-silting one row per day — so this is
    # two cheap reads, not the full scans pp_production forces.
    # NO COALESCE ON THE SUM, AND A COUNT BESIDE IT. A month nobody has entered
    # a plan for is not a plan of nought, and wrapping the sum in COALESCE(..,0)
    # made it one: through 1-3 November, before the month was loaded, this
    # reported a plan of 0 CuM against 966 CuM moved. The same rule the despatch
    # plan already follows, and the de-silting row below it.
    #
    # The count is what separates the two cases the sum cannot: no rows at all
    # (nobody planned) from rows that genuinely plan zero overburden that day.
    plan = plan_one(text("""
        SELECT SUM(CASE WHEN Prod_date = :rd
                   THEN OB_QTY_Cum END) AS td_plan,
               SUM(OB_QTY_Cum)          AS mtd_plan,
               COUNT(CASE WHEN Prod_date = :rd THEN 1 END)                AS td_n,
               COUNT(*)                                                   AS mtd_n
        FROM minehub.excavation_plan
        WHERE Prod_date BETWEEN :mf AND :rd
    """), {"mf": mf, "rd": rd})

    # Variant '4' is de-silting, and Qty is VARCHAR here — the same filter and
    # cast services/production.py uses, so the two screens cannot disagree.
    #
    # GROUPED BY DAY, not summed outright, because the days IMOS has answered
    # for are needed as well as the total: they are what stops the mine's own
    # figure standing in for a day already filed. The table is one row per day,
    # so this costs nothing over the SUM it replaces.
    silt_rows = plan_rows(text("""
        SELECT Prod_date AS d, SUM(Qty) AS q
        FROM minehub.day_wise_excavation
        WHERE Variant = '4' AND Prod_date BETWEEN :mf AND :rd
        GROUP BY Prod_date
    """), {"mf": mf, "rd": rd})
    silt_days = {r.d for r in silt_rows if r.q is not None}
    silt_td_sap = next((_f(r.q) for r in silt_rows if r.d == rd), None)
    silt_mtd_sap = sum(_f(r.q) or 0.0 for r in silt_rows) or None

    # The de-silting plan, out of Postgres and matched by date in Python.
    silt_plan = desilt_svc.plan_for(mf, rd)
    sp_td = silt_plan.get(rd)
    sp_mtd = round(sum(silt_plan.values()), 3) if silt_plan else None

    # The mine's own de-silting figure for days IMOS has not filed, on exactly
    # the rule ore, overburden and COB follow: it stands in, it never competes.
    # The moment IMOS answers for a day, that day's typed figure stops counting
    # and the row goes back to being the feed's — no intervention, because
    # `silt_days` is recomputed on every request.
    # NO SETTLEMENT WINDOW HERE. The IMOS feed stopped after 4 November 2026,
    # so there is no late arrival to wait for and no silence to interpret --
    # the mine's entry is the only de-silting figure that will ever exist for
    # these days. See the note on `settle` in _estimates.
    s_td, s_mtd, _ = _estimates(db, mf, rd, silt_days, "SILT", settle=False)
    silt_td = (silt_td_sap or 0.0) + s_td or None
    silt_mtd = (silt_mtd_sap or 0.0) + s_mtd or None

    def rows(ob_act: float, ob_plan: float | None, silt_act: float | None,
             silt_plan_qty: float | None, manual: float = 0.0,
             silt_manual: float = 0.0, which: str = "mtd") -> list[dict]:
        return [
            # no_plan here means "this month was never entered", which is a
            # temporary state somebody can fix -- unlike de-silting below,
            # where no plan table exists at all. The screen says which.
            {"key": "ob", "label": "Overburden", "unit": "CuM",
             "plan": _r(ob_plan) if ob_plan is not None else None,
             "actual": _r(ob_act),
             "pct": prod_svc._pct(ob_act, ob_plan),
             "no_plan": ob_plan is None,
             "source": _source(ob_act - manual, manual),
             "manual_qty": _r(manual) or None},
            # get_desilt_actual reports nothing rather than nought when there
            # was none; matched here so the two screens read alike. no_plan is
            # now a fact about the month rather than about de-silting -- it
            # says this month has no uploaded plan, not that none can exist.
            {"key": "desilt", "label": "De-Silting", "unit": "CuM",
             "plan": _r(silt_plan_qty) if silt_plan_qty is not None else None,
             "actual": _r(silt_act) if silt_act else None,
             # AN ACHIEVEMENT NEEDS BOTH HALVES. A day with a plan and no
             # actual is not 0% — get_desilt_actual returns None both when no
             # de-silting was done and when IMOS has not filed the day yet,
             # and the two are indistinguishable here. Printing 0.0% beside a
             # dash would read as a failed day when the figure may simply not
             # have arrived, so the cell stays empty until the actual does.
             "pct": (prod_svc._pct(silt_act, silt_plan_qty)
                     if (silt_plan_qty and silt_act) else None),
             "no_plan": silt_plan_qty is None,
             # IMOS or the mine's own entry, recomputed every request — the
             # same three-way label the production rows carry.
             "source": _source((silt_act or 0.0) - silt_manual, silt_manual),
             "manual_qty": _r(silt_manual) or None},
        ] + shifting_rows(which)

    # ── Shifting, from the mine's own two tables ────────────────────────
    # minehub.shifting_plan and minehub.shifting_actual, uploaded and typed
    # through "Enter Shifting Plan" and "Enter Shifting Actual". They sit in
    # this card rather than a card of their own because they are the same
    # statement as the two rows above: material moved against a target, in
    # CuM, on the same two periods. Laid out by _SHIFT_DISPLAY, which puts LG
    # and Rehandling on one line -- see the note there.
    #
    # POSTGRES IS NOT ALWAYS REACHABLE from here, and the shifting rows are
    # dropped entirely when it is not. Showing them as zero would report a
    # mine that moved nothing; showing a dash would have somebody chase a
    # figure that exists. Absent rows say the least untrue thing, and the
    # footnote names where they come from.
    shift = shifting_svc.totals_detached(mf, rd, rd)

    def shifting_rows(which: str) -> list[dict]:
        if not shift:
            return []
        out = []
        for key, label, codes in _SHIFT_DISPLAY:
            # SUMMED, BUT None IS NOT NOUGHT. A row only carries a figure once
            # at least one of its parts does; two materials nobody has entered
            # still read "no plan" rather than a plan of 0 CuM. The same rule
            # the overburden plan above follows, for the same reason.
            p_parts = [shift[c][f"{which}_plan"] for c in codes]
            a_parts = [shift[c][f"{which}_actual"] for c in codes]
            plan = (sum(x for x in p_parts if x is not None)
                    if any(x is not None for x in p_parts) else None)
            act = (sum(x for x in a_parts if x is not None)
                   if any(x is not None for x in a_parts) else None)
            # Nothing entered and nothing planned is not a row worth a line of
            # dashes, but a plan with no actual IS -- that is the day somebody
            # has not filed yet, and it should be visible.
            if plan is None and act is None:
                out.append({"key": key, "label": label, "unit": "CuM",
                            "plan": None, "actual": None, "pct": None,
                            "no_plan": True, "source": SRC_MANUAL,
                            "manual_qty": None})
                continue
            out.append({
                "key": key,
                "label": label,
                "unit": "CuM",
                "plan": _r(plan) if plan is not None else None,
                "actual": _r(act) if act is not None else None,
                # BOTH HALVES OR NO PERCENTAGE, the rule this card already
                # applies to de-silting: a plan with no actual yet is not 0%.
                "pct": (prod_svc._pct(act, plan)
                        if (plan and act is not None) else None),
                "no_plan": plan is None,
                # Always the mine's own entry -- there is no feed for these.
                "source": SRC_MANUAL,
                "manual_qty": _r(act) if act is not None else None,
            })
        return out

    def ob_plan(total, n) -> float | None:
        """None when nothing was planned for the window at all.

        A window WITH plan rows whose overburden sums to nothing is a real
        plan of zero — the ore faces carry OB_QTY_Cum = '0' — and must keep
        reading as 0, not as "no plan". Only the absence of rows is unknown.
        """
        if not n:
            return None
        return _f(total) or 0.0

    return {
        "td":  rows(ob_td,  ob_plan(plan.td_plan, plan.td_n), silt_td,
                    sp_td,  e_td,  s_td, "td"),
        "mtd": rows(ob_mtd, ob_plan(plan.mtd_plan, plan.mtd_n), silt_mtd,
                    sp_mtd, e_mtd, s_mtd, "mtd"),
    }


def get_executive_summary(db: Session, report_day: date,
                          stock_as_on: date) -> dict[str, Any]:
    """The whole report: stock at one date, performance TD and MTD at another.

    TD AND MTD ARE BUILT TOGETHER, not by calling the same code twice with
    different dates. TD is the last day of the MTD window, so every row it needs
    is already in the MTD fetch; asking the database for it again doubled the
    page's cost and could, if a row landed between the two calls, return a TD
    that was not a subset of its own month.
    """
    mtd_from = report_day.replace(day=1)
    qty = _prod_qty(db, mtd_from, report_day)
    prod = _production_both(db, mtd_from, report_day, qty)
    # Overburden comes out of the scan `qty` already did — see _excavation.
    exca = _excavation(db, mtd_from, report_day,
                       qty.ore.get(_OB_NO, (0.0, 0.0)), qty.ob_days)
    desp = _despatch_both(db, mtd_from, report_day)
    plant = _plant_both(db, mtd_from, report_day)

    def block(per: str) -> dict:
        # ORE AND CONCENTRATE ARE TOTALLED SEPARATELY -- see ORE_GRADES. The
        # same rows the builder produced, dealt into two tables; neither figure
        # is recomputed and the two still add back to what the one table showed.
        ore_rows = [r for r in prod[per] if r["grade"] in ORE_GRADES]
        cob_rows = [r for r in prod[per] if r["grade"] not in ORE_GRADES]
        return {
            "production": ore_rows,
            "production_total": _weighted(ore_rows),
            "cob": cob_rows,
            "cob_total": _weighted(cob_rows),
            "despatch": {c: desp[per].get(c, []) for c in MINES_CUSTOMERS},
            "despatch_total": {c: _weighted(desp[per].get(c, []))
                               for c in MINES_CUSTOMERS},
            "plant": plant[per],
            "plant_total": _weighted(plant[per]),
            # OB and De-Silting, the same figures the MIS dashboard reports.
            "excavation": exca[per],
        }

    return {
        "report_day": report_day.isoformat(),
        "stock_as_on": stock_as_on.isoformat(),
        "mtd_from": mtd_from.isoformat(),
        "stock": stock_svc.get_stock_position(stock_as_on),
        "td": block("td"),
        "mtd": block("mtd"),
        # OUTSIDE td/mtd, UNLIKE EVERY OTHER BLOCK ON THIS PAGE. Dewatering
        # carries its own window: the mine files it in arrears and the totals
        # cover the days actually entered, which is usually not the month the
        # rest of the page reports. Splitting it into the two period
        # dictionaries would lose that, and a reader would have no way to see
        # that the figures beside "MTD" cover thirteen days of thirty-one.
        # None means the platform database could not be read -- not that
        # nothing was pumped.
        "dewatering": dewatering_svc.summary_detached(
            mtd_from, report_day, report_day),
    }
