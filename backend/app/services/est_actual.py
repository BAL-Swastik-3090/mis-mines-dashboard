"""The mine's own figure, for the days SAP has not answered for yet.

SAP posts production in arrears. Until it does, the only number that exists
for yesterday is the one the mine typed into minehub.prev_day_actual, and a
screen built on SAP alone opens on a zero for the day everybody has just
finished discussing. The Executive Summary has stood the estimate in for that
gap since September; this module is the same rule, extracted, so the Lost Cost
Matrix and the COB matrix can follow it without each inventing their own.

── THE ESTIMATE STANDS IN, IT DOES NOT COMPETE ──────────────────────────────
A day is one source or the other, never a blend. PRESENCE of a posting is the
test, not a non-zero value: SAP having answered a day with zero is still SAP
answering, and a hand-typed figure must not argue with it.

── NOTHING IS STORED TO WORK THIS OUT ───────────────────────────────────────
The estimate stays in the table after SAP posts, so "what it was" and "what it
is" are both still on disk and the handover is simply the two being present
for one day. No flag to set, nothing to go stale, and it reads the same
whoever asks and whenever.

── IT IS AN ESTIMATE, AND THE DIFFERENCE IS LARGE ───────────────────────────
Over the 41 days to 15 November 2026 where both exist, the two differ by 37%
on the average day and by 100% on the worst, and the estimate runs 19% LOW
across the span as a whole. In the LCM a low actual means a BIGGER deviation,
so a window still waiting on SAP overstates the loss and settles downward when
SAP speaks. That is why every caller reports which source it used rather than
printing one number as though it were the same thing either way.
"""
from __future__ import annotations

import logging

from datetime import date

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# What the mine types, and what each row means in the matrices that read it.
MAT_ORE = "ORE"
MAT_OB = "OB"
MAT_COB = "COB"            # concentrate OUT of the plant, not the feed in

SRC_SAP, SRC_MANUAL, SRC_MIXED = "sap", "manual", "mixed"


def posted_days(db: Session, sql: str, params: dict) -> set[date]:
    """The days a SAP query returned a row for.

    The caller supplies the query because the filter differs -- plant and
    material are not the same for ore, overburden and concentrate -- but the
    test never does: one row for a day means SAP has answered it.

    ON THE FEED, like every other SAP read. It was on balcorpdb, which made
    lcm_cob ask ONE question of TWO databases: the concentrate figure came
    through sap_one, and the test for whether SAP had answered that day came
    straight from MySQL, four lines later. The two copies do not hold the same
    rows, so the figure and the test that qualifies it could disagree -- a day
    SAP had posted could be counted as unanswered and quietly estimated over.

    The caller's SQL must therefore touch SAP tables only, which is already
    what this function is for; sap_rows falls back to the MySQL session it is
    handed if the feed is unreachable, so the old behaviour is still the floor.
    """
    from app.services.sap_source import sap_rows
    return {r[0] for r in sap_rows(db, text(sql), params) if r[0] is not None}


def rows(fd: date, td: date, materials: tuple[str, ...]
         ) -> list[tuple[date, str, float]]:
    """(day, material, figure) for a window, straight from minehub.

    The Executive Summary needs the rows rather than a total -- it splits the
    ore figure across grades and reports the day each one arrived -- so it
    reads them here instead of opening a fourth session of its own.

    An unreachable minehub yields no rows, for the reason `estimate` gives.
    """
    try:
        from app.minehub_db import SessionLocal
        if SessionLocal is None:
            return []
        pg = SessionLocal()
    except Exception:                                       # noqa: BLE001
        logger.warning("minehub unavailable for the previous day's actual",
                       exc_info=True)
        return []
    try:
        return [(r.d, str(r.m), float(r.q or 0)) for r in pg.execute(text("""
            SELECT data_date AS d, material AS m, est_actual AS q
            FROM minehub.prev_day_actual
            WHERE data_date BETWEEN :f AND :t AND material IN :mats
        """).bindparams(bindparam("mats", expanding=True)),
            {"f": fd, "t": td, "mats": list(materials)})]
    except Exception:                                       # noqa: BLE001
        logger.warning("the previous day's actual could not be read",
                       exc_info=True)
        return []
    finally:
        pg.close()


_NOTHING = {"qty": 0.0, "days": 0, "last_day": None}


def estimate(fd: date, td: date, material: str, covered: set[date],
             settle: bool = True) -> dict:
    """The mine's figure for the days inside the window that SAP has not posted.

    `settle` applies SETTLE_DAYS (defined below, called at run time): past the
    window SAP's silence is the answer and the mine's figure stops standing
    in. Pass False only for a feed that has stopped for good, as de-silting's
    has -- there the entered figure is the record, not a stand-in.

    Returns the tonnage to ADD to the SAP figure, how many days it came from,
    and the last day it covers -- which is what a screen needs to say "filled
    to the 15th" rather than leaving a reader to guess how much is estimated.

    IT OPENS ITS OWN SESSION AND TAKES NONE. The table lives in minehub while
    every caller here is mid-way through a balcorpdb query -- the Lost Cost
    Matrix, the COB matrix, Reality Check and the Executive Summary are all
    built on MySQL -- so the session they hold cannot read it. Same arrangement
    as lcm_settings.resolve_detached, and for the same reason.

    A MINEHUB IT CANNOT REACH MEANS NO ESTIMATE, NOT AN ERROR. Every caller
    adds this to a SAP figure, so returning nothing degrades the screen to
    SAP-only -- which is exactly what it showed before any of this existed.
    Raising instead would take down the Executive Summary, the LCM and Reality
    Check together over a figure that is, by construction, the optional half.
    """
    try:
        from app.minehub_db import SessionLocal
        if SessionLocal is None:
            return dict(_NOTHING)
        pg = SessionLocal()
    except Exception:                                       # noqa: BLE001
        logger.warning("minehub unavailable for the previous day's actual",
                       exc_info=True)
        return dict(_NOTHING)

    try:
        rows = pg.execute(text("""
            SELECT data_date AS d, est_actual AS q
            FROM minehub.prev_day_actual
            WHERE material = :m AND data_date BETWEEN :f AND :t
        """), {"m": material, "f": fd, "t": td}).fetchall()
    except Exception:                                       # noqa: BLE001
        logger.warning("the previous day's actual could not be read",
                       exc_info=True)
        return dict(_NOTHING)
    finally:
        pg.close()

    qty = 0.0
    days: list[date] = []
    for r in rows:
        if r.d in covered:
            continue                      # SAP has spoken for this day
        if settle and is_settled(r.d):
            # SAP HAS HAD LONG ENOUGH; its silence is now the answer. The Lost
            # Cost Matrix and the COB matrix read this, and without the window
            # they would go on standing the mine's figure in for a day SAP has
            # finished with -- for ever, since nothing is coming to replace it
            # -- while the Executive Summary and the MIS Dashboard had already
            # let it settle. The three would then disagree about November for
            # the rest of the year. See SETTLE_DAYS.
            continue
        qty += float(r.q or 0)
        days.append(r.d)
    return {
        "qty": round(qty, 2),
        "days": len(days),
        "last_day": max(days) if days else None,
    }


def source_of(sap_qty: float, est_qty: float) -> str:
    """Which label a figure has earned.

    Recomputed every request, so it follows the data: the moment SAP posts the
    last outstanding day, the figure becomes `sap` with nothing to intervene.
    """
    if est_qty and sap_qty:
        return SRC_MIXED
    if est_qty:
        return SRC_MANUAL
    return SRC_SAP


# ── The covered-days rule, in one place ──────────────────────────────────────
# WHY THIS IS HERE AND NOT IN EACH SCREEN. `estimate` and `fill_by_day` both
# take a `covered` set and neither can check it: hand them a set built on a
# different rule and they fill days another screen has already closed, or
# leave blank a day another screen has filled. That is how the Executive
# Summary came to report 6,829 MT of ore for 1-10 December 2026 while the MIS
# Dashboard reported 5,578 for the same window -- one screen stood the mine's
# figure in for the 10th and the other had no such rule at all.
#
# ── PER MATERIAL, NOT PER DAY ────────────────────────────────────────────────
# This was once "any posting at the mine closes the whole day". That reads a
# day SAP answered with ore alone as having answered for overburden too, so
# the overburden row went to nought while the mine had recorded real work:
# 8, 9 and 10 December 2026 lost 1,950, 1,680 and 2,118 CuM that way. Ore and
# overburden are separate postings made at separate times -- SAP posting one
# says nothing about the other -- so each material is now asked about itself.
#
# ── WHY THAT IS SAFE, WHICH IT WAS NOT BEFORE ────────────────────────────────
# Asking per material on its own re-opens what the per-day rule was written to
# stop. On 16 November 2026 SAP posted overburden and no ore at all, and a
# month later it still shows no ore: SAP has closed that day with nought ore.
# A bare per-material rule would stand the mine's typed 242 MT in for it, and
# would go on doing so for ever, because nothing would ever arrive to replace
# it. A stale estimate that never settles is worse than the zero it corrects.
#
# SETTLE_DAYS is what makes the difference. Inside the window SAP may still be
# posting, so the mine's figure stands in and is labelled as the mine's.
# Outside it, SAP's silence IS the answer and the figure is left as SAP has
# it. Every day therefore settles on its own, with nothing to flag or clear.
#
# ── WHERE THE NUMBER CAME FROM ───────────────────────────────────────────────
# Measured, not chosen. Over 1 June - 10 December 2026 every day where the
# mine typed a non-zero figure that SAP had no row for was aged either 1, 2 or
# 3 days -- SAP still arriving -- or 25 and 79 days -- SAP long settled. Days
# 4 to 24 held nothing at all. Seven sits in the middle of that empty band, so
# it separates the two cases with room on both sides, and it is a week, which
# is a thing the mine can be told. Re-measure before moving it:
# the scratch query is in the audit of 11 December 2026.
#
# A DAY SAP IS WHOLLY SILENT ON IS STILL FILLED, inside the window. That is the
# ordinary case -- SAP has simply not reached yesterday -- and it is what the
# Executive Summary has done since September. What is NOT filled is a day the
# mine typed nothing for: no row, no stand-in, and the screen shows blank.
# Production that never happened was never typed, so it stays blank, which is
# the behaviour the mine relies on.
SETTLE_DAYS = 7

_MINE_PLANT = "1200"
_COB_PLANT = "1210"
#: Concentrate is identified by description: the mine never asked SAP for a
#: material split, and the plant also posts tailings against this plant.
_COB_MATERIAL = "CONCENTRATE WITH STD MOISTURE"
_OB_NO = "000000000016000009"
_ORE_NOS = ("000000000025000001", "000000000025000002", "000000000025000003")


def posted_days_by_material(db: Session, fd: date, td: date
                            ) -> dict[str, set[date]]:
    """{ORE|OB|COB: the days SAP has posted that material}, in one scan.

    PRESENCE OF A ROW, NOT A NON-ZERO VALUE. SAP answering with nought is
    still SAP answering, and a hand-typed figure must not argue with it.

    Nothing is cached: a late posting becomes part of the answer the moment it
    lands, with no flag to set and nothing to go stale.
    """
    from app.services.sap_source import sap_rows
    out = {MAT_ORE: set(), MAT_OB: set(), MAT_COB: set()}
    for r in sap_rows(db, text("""
        -- EVERY COUNTER IS SCOPED TO ITS PLANT. The concentrate plant
        -- CONSUMES ore as feed, so it carries rows with the mine's own ore
        -- material numbers against plant 1210. Counting those as the mine
        -- having posted ore marks a day answered that the mine never filed,
        -- and the day-wise table then shows nought instead of the figure the
        -- mine recorded. _prod_qty in executive_summary.py scopes by plant
        -- for this reason; this query must agree with it exactly.
        SELECT POSTING_DATE AS d,
               SUM(CASE WHEN PLANT = :plant AND MATERIAL_NO = :ob
                        THEN 1 ELSE 0 END)                          AS ob,
               SUM(CASE WHEN PLANT = :plant
                         AND MATERIAL_NO IN (:o1, :o2, :o3)
                        THEN 1 ELSE 0 END)                          AS ore,
               SUM(CASE WHEN PLANT = :cob_plant
                         AND MATERIAL_DESC = :cob_desc
                        THEN 1 ELSE 0 END)                          AS cob
          FROM pp_production
         WHERE PLANT IN (:plant, :cob_plant)
           AND POSTING_DATE BETWEEN :f AND :t
         GROUP BY POSTING_DATE
    """), {"ob": _OB_NO, "o1": _ORE_NOS[0], "o2": _ORE_NOS[1], "o3": _ORE_NOS[2],
           "plant": _MINE_PLANT, "cob_plant": _COB_PLANT,
           "cob_desc": _COB_MATERIAL, "f": fd, "t": td}):
        if r.d is None:
            continue
        if int(r.ob or 0):  out[MAT_OB].add(r.d)
        if int(r.ore or 0): out[MAT_ORE].add(r.d)
        if int(r.cob or 0): out[MAT_COB].add(r.d)
    return out


def is_settled(day: date, as_of: date | None = None) -> bool:
    """Has SAP had long enough that its silence is the answer?"""
    return ((as_of or date.today()) - day).days > SETTLE_DAYS


def fill_by_day(fd: date, td: date, materials: tuple[str, ...],
                covered: dict[str, set[date]],
                as_of: date | None = None) -> dict[tuple[date, str], float]:
    """Per-day stand-in figures, for a table that shows a row per day.

    `estimate` returns one total, which is all a period card needs. A day-wise
    table needs to know WHICH days it is filling, so it can mark them -- hence
    this, over the same rows and the same rule.

    A material absent from `covered` is treated as having no covered days,
    which fills every day it has a figure for -- never the reverse, because
    silently filling nothing is the failure that is hard to see.

    A TYPED ZERO STANDS IN; it means the mine moved nothing, which is a figure.
    `rows` reads a NULL `est_actual` as 0.0 and so cannot tell the two apart --
    checked 11 December 2026, the table holds no NULL in ORE, OB, COB or SILT
    (it does hold genuine zeros: 10 in OB, 5 in ORE), so the distinction is not
    live. If a NULL ever lands it will read as a confident nought rather than
    as the mine not having said, and `rows` is where that must be fixed.
    """
    out: dict[tuple[date, str], float] = {}
    for day, mat, qty in rows(fd, td, materials):
        if day in covered.get(mat, set()):
            continue                      # SAP has spoken for this material
        if is_settled(day, as_of):
            continue                      # SAP's silence has become the answer
        out[(day, mat)] = qty
    return out
