"""
Insights service.

Two responsibilities:
  1. compute_reality_check()  — pure SQL math, no LLM, fast.
  2. generate_insights()      — fetches data, calls the AI gateway, returns narrative.

Enhancements active:
  #2  Exception alerting — CRITICAL/ON TRACK opening in narrative
  #3  Rolling 7-day consecutive trend — called out explicitly
  #4  Cost context — BD hours → lost ore MT in equipment section
  #5  Revenue projection — Rs/MT × despatch volume
  #6  Scheduled digest — cached result served until next refresh
  #1  Today vs Yesterday comparison (shift proxy)
"""
import asyncio
import calendar
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import AsyncIterator

import httpx
from sqlalchemy.orm import Session

from app.services import est_actual
from app.services import llm
from app.services import breakdown as bd
from app.services.oee import EXCAVATORS as OEE_EXCAVATORS
from sqlalchemy import text

# Production figures are net of SAP reversal documents — see sap_movement.
from app.services.sap_movement import PRODUCTION_QTY, CONSUMPTION_QTY

from ..config import get_settings
from ..schemas.insights import RealityCheckRow, RealityCheckResponse, InsightsResponse
from app.services.despatch import MINES_HAULIER_PARAMS
from app.services.sap_source import DESPATCHED, one_row_per_truck, sap_one, sap_rows

# one_row_per_truck() was imported here and the predicate spelled {_ONE_TRUCK}
# in the two despatch queries below -- but the name was never bound, so both
# raised NameError inside their own `except Exception`, and
# _despatch_mtd_actual returned None and _despatch_split_mtd returned {} on
# every call since the import was added. The AI digest and Reality Check have
# shown no despatch actual at all for that whole time, silently, because a
# missing figure there reads as "no data" rather than as a fault. Found on
# 4 December 2026 while moving despatch onto the gate-out date.
_ONE_TRUCK = one_row_per_truck()
from app.services.plan_source import plan_one, plan_rows


# ── Configurable constants ──────────────────────────────────────
_ORE_PRICE_PER_MT: float    = 4200.0    # Rs/MT Chrome Ore — update to current price
_FLEET_CAP_MT_PER_HR: float = 150.0    # benchmark excavator ore output per hour (BD loss calc)

# ── In-memory insights cache (date string → serialized response) ─
_insights_cache: dict[str, dict] = {}


# ── helpers ────────────────────────────────────────────────────

logger = logging.getLogger(__name__)


def _f(v) -> float:
    return float(v or 0)


def _verdict(uplift: float | None) -> str:
    if uplift is None:
        return "NO_DATA"
    if uplift <= 1.5:
        return "ACHIEVABLE"
    if uplift <= 3.5:
        return "STRETCH"
    return "NOT_FEASIBLE"


def _month_bounds(ref: date) -> tuple[date, date]:
    """Return (first_day, last_day) of ref's month."""
    first = ref.replace(day=1)
    last  = ref.replace(day=calendar.monthrange(ref.year, ref.month)[1])
    return first, last


# ── plan queries ───────────────────────────────────────────────

def _latest_plan_month(db: Session) -> tuple[date, date]:
    """Return (first, last) of the most recent month that has excavation plan data."""
    row = plan_one(text(
        "SELECT MAX(Prod_date) AS mx FROM minehub.excavation_plan"
    ))
    if not row or not row.mx:
        today = date.today()
        return today.replace(day=1), today
    latest: date = row.mx
    first = latest.replace(day=1)
    last  = latest.replace(day=calendar.monthrange(latest.year, latest.month)[1])
    return first, last


def _ore_ob_full_month_plan(db: Session, first: date, last: date) -> dict:
    """Full-month ore and OB plan, summed from the DAILY plan.

    WAS mines_monthly_excavation_plan, ON balcorpdb. That table was the mine's
    monthly target typed once per month, and it was used because the daily
    table filled in day by day as the month ran -- summing it on 18 August
    returned 17 of 31 days and understated the month by about 82%.

    THAT IS NO LONGER HOW THE DAILY PLAN ARRIVES. The mine now uploads the
    whole month at once through the Excavation Plan screen, so every month
    from April 2026 lands complete on day one: December 2026 held all 31 days
    on the 10th. Summing the daily plan over the month IS the monthly plan,
    and it is the figure the rest of the platform already plans against.

    THE TWO AGREED ANYWAY, where both existed -- ore within 1% from April 2026
    and exact from July, OB exact for October and November. December 2026 has
    no monthly row at all, so this panel was already falling back to the daily
    table before this change.

    WHAT IS GAINED, besides losing a MySQL table: the monthly table held OB in
    a free-text Remarks column, because Tonnage is a tonnes column and OB is
    cubic metres. Every OB figure on this panel was a regex over strings a
    clerk had typed -- '38097 CUM', '4238cum', '21,638' -- and a row that did
    not start with a number was silently uncounted. OB_QTY_Cum is a number.

    `source` still says which it is, and `partial` is now the honest version of
    the old fallback flag: not "no monthly row was filed" but "the daily plan
    does not cover every day of this month", which is the only way this figure
    can still understate the target.
    """
    row = plan_one(text("""
        SELECT COALESCE(SUM(ORE_QTY), 0)      AS ore_plan,
               COALESCE(SUM(OB_QTY_Cum), 0)   AS ob_plan,
               COUNT(DISTINCT Prod_date)      AS days_covered
          FROM minehub.excavation_plan
         WHERE Prod_date BETWEEN :f AND :t
    """), {"f": first, "t": last})

    # plan_one returns None when minehub cannot be reached -- the same blank
    # this panel has always shown for a month with no plan.
    if row is None:
        return {"ore": 0.0, "ob": 0.0, "source": "unavailable",
                "ob_unparsed": 0, "days_covered": 0, "days_in_month": 0}

    days_in_month = (last - first).days + 1
    covered = int(row.days_covered or 0)
    return {
        "ore": _f(row.ore_plan),
        "ob": _f(row.ob_plan),
        "source": "daily_plan" if covered >= days_in_month else "daily_partial",
        # Kept at 0 so the shape does not change for callers. Nothing is parsed
        # out of free text any more, so nothing can fail to parse.
        "ob_unparsed": 0,
        "days_covered": covered,
        "days_in_month": days_in_month,
    }


def _cob_full_month_plan(db: Session, first: date, last: date) -> float:
    row = plan_one(text("""
        SELECT COALESCE(SUM(Concentrate_qty), 0) AS cob_plan
        FROM   minehub.cobp_plan
        WHERE  Plan_date BETWEEN :f AND :t
    """), {"f": first, "t": last})
    return _f(row.cob_plan)


def _despatch_full_month_plan(db: Session, first: date, last: date) -> float:
    row = plan_one(text("""
        SELECT COALESCE(SUM(Grand_Total_Qty), 0) AS d_plan
        FROM   minehub.despatch_plan
        WHERE  Plan_date BETWEEN :f AND :t
    """), {"f": first, "t": last})
    return _f(row.d_plan)


# ── actual queries ─────────────────────────────────────────────

def _production_mtd(db: Session, from_date: date, to_date: date) -> dict:
    """Ore, overburden and concentrate for the window.

    WHERE SAP HAS NOT POSTED A DAY, THE MINE'S OWN FIGURE STANDS IN -- the
    same rule as the Executive Summary and the Lost Cost Matrix, and the same
    implementation, services/est_actual.py, so the three cannot drift apart.

    It matters more here than anywhere else on the dashboard. Reality Check
    divides the remaining gap by the days left to get the uplift a shift
    manager is being asked for, so a day SAP has not posted does not merely
    read low -- it is counted as nil production, inflating the gap AND the
    multiple. On 18 November the narrative beneath this table read the last
    three days as "0 -> 0 -> 0 MT" for exactly that reason.

    DESPATCH IS DELIBERATELY NOT INCLUDED. It comes from the gate record,
    written when the truck is weighed rather than posted in arrears, and it is
    current to today -- there is no gap for an estimate to fill. Only
    pp_production lags.
    """
    row = sap_one(db, text(f"""
        SELECT
            -- Match on MATERIAL_NO, not MATERIAL_DESC. The description list
            -- carried '40-52%        CHROME ORE' with eight spaces while the
            -- data holds '40-52% CHROME ORE' with one, so every MG posting was
            -- silently dropped: 6,210 of 9,304 MT for 1-18 Aug, 67% of the ore
            -- actual. Codes are stable, descriptions are not, and Production
            -- and LCM already key on the codes.
            SUM(CASE WHEN PLANT='1200' AND MATERIAL_NO IN (
                    '000000000025000001',
                    '000000000025000002',
                    '000000000025000003')  THEN ({PRODUCTION_QTY}) ELSE 0 END) AS ore,
            SUM(CASE WHEN PLANT='1200' AND MATERIAL_DESC='OVERBURDEN'
                                           THEN ({PRODUCTION_QTY}) ELSE 0 END) AS ob,
            SUM(CASE WHEN PLANT='1210' AND MATERIAL_DESC='CONCENTRATE WITH STD MOISTURE'
                                           THEN ({PRODUCTION_QTY}) ELSE 0 END) AS cob
        FROM pp_production
        WHERE POSTING_DATE BETWEEN :f AND :t
    """), {"f": from_date, "t": to_date})
    # ── WHICH DAYS THE MINE HAS BEEN POSTED FOR ─────────────────────
    # FROM THE SHARED RULE, NOT A COPY OF IT. This page quotes the same ore,
    # overburden and concentrate actuals as the Executive Summary and the MIS
    # Dashboard, so it must decide "has SAP answered this day" exactly as they
    # do -- or the three are not three views of one month.
    #
    # It used to build its own set here, one for the whole mine rather than
    # one per material, mirroring what the Executive Summary did at the time.
    # Both have since moved: a day SAP answered with ore alone was reading as
    # having answered for overburden too, which sent the overburden figure to
    # nought while the mine had recorded real work. est_actual now holds the
    # one rule -- per material, with a settlement window so a day SAP has
    # finished with is not estimated for ever. See the note there, and the
    # 16 November 2026 case it turns on.
    cov = est_actual.posted_days_by_material(db, from_date, to_date)

    out = {}
    for key, material in (("ore", est_actual.MAT_ORE),
                          ("ob",  est_actual.MAT_OB),
                          ("cob", est_actual.MAT_COB)):
        sap = _f(getattr(row, key))
        est = est_actual.estimate(from_date, to_date, material, cov[material])
        out[key] = sap + est["qty"]
        # Kept alongside so the table can say which it is showing. A day with
        # NEITHER a posting nor a typed figure stays absent from both -- there
        # is nothing to stand in with, and inventing one would be worse.
        out[f"{key}_sap"] = sap
        out[f"{key}_estimated"] = est["qty"]
        out[f"{key}_est_days"] = est["days"]
        out[f"{key}_source"] = est_actual.source_of(sap, est["qty"])
    return out


def _despatch_mtd_actual(db: Session, from_date: date, to_date: date) -> float | None:
    """MTD despatch actual from zsd_outbound_despatch via CUSTOMERNO.

    Filter must match despatch.py's get_actuals_summary() exactly so Reality Check
    / AI Insights agree with the Despatch dashboard section's own numbers. The
    haulier predicate is imported from there rather than retyped - see
    MINES_HAULIER_SQL for why it tests the weighbridge as well as the
    transporter.
    """
    try:
        row = sap_one(db, text(f"""
            SELECT COALESCE(SUM(z.NETWEIGHT), 0) AS actual
            FROM (
                SELECT DELIVERYNO,
                       MAX(CAST(NULLIF(TRIM(NETWEIGHT),'') AS DECIMAL(16,3))) AS NETWEIGHT
                FROM   zsd_outbound_despatch
                WHERE  GATEOUTDATE BETWEEN :f AND :t
                  AND  {DESPATCHED}
                  AND  CUSTOMERNO IN ('BAL', 'JABAMOYEE')
                  AND  (COALESCE(WEIGHBRIDGE, '') = :wb OR COALESCE(TRANSPORTER, '') LIKE :hauler)
                  AND  {_ONE_TRUCK}
                GROUP  BY DELIVERYNO
            ) z
        """), {"f": from_date, "t": to_date, **MINES_HAULIER_PARAMS})
        val = _f(row.actual) if row else None
        return val if val and val > 0 else None
    except Exception:
        return None


# ── dewatering: on the platform database, not the shared MySQL one ──────────
#
# WHY THESE TWO OPEN THEIR OWN SESSION. Dewatering moved to
# minehub.dewatering_daily_data when the entry form was built; the old MySQL
# pivot `mines_dewatering_daily_data` took its last row on 15 October 2026.
# Everything else in this module reads MySQL, and every caller -- the reality
# check, the prompt builder, the streaming path, the digest -- hands down one
# MySQL session. Threading a second session through all of them to reach two
# functions would touch the routers and every test that builds this service by
# hand, so these follow the convention already used by equipment_plan
# .resolve_detached and desilting_plan.plan_for: a session of their own, and
# never raising.
#
# AND WHY THEY RETURN None RATHER THAN ZEROS WHEN IT IS DOWN. Postgres here is
# reached over the VPN and is not always up. Zero cubic metres disposed is a
# claim about the mine; an unreachable database is a claim about the network,
# and telling a language model the first when the second is true is how a
# confident sentence about a pumping failure gets written about a VPN drop.
def _minehub_session():
    """A minehub session, or None if the platform database is not there."""
    try:
        from app.minehub_db import SessionLocal
        if SessionLocal is None:
            return None
        return SessionLocal()
    except Exception:                                       # noqa: BLE001
        logger.warning("minehub session unavailable for dewatering",
                       exc_info=True)
        return None


def _dewatering_mtd(db: Session, from_date: date, to_date: date) -> dict:
    """Period totals. `available` False means nobody knows, not nothing moved.

    `db` is accepted and ignored: it is the MySQL session every other helper
    here takes, and keeping the signature means the callers did not change.
    """
    blank = {"disp_plan": 0.0, "disp_act": None, "pump_plan": 0.0,
             "pump_act": None, "available": False}
    pg = _minehub_session()
    if pg is None:
        return blank
    try:
        row = pg.execute(text("""
            SELECT COALESCE(SUM(plan_disposal_m3),   0) AS disp_plan,
                   COALESCE(SUM(actual_disposal_m3), 0) AS disp_act,
                   COALESCE(SUM(plan_pump_hr),       0) AS pump_plan,
                   COALESCE(SUM(actual_pump_hr),     0) AS pump_act,
                   COUNT(*)                             AS days
            FROM   minehub.dewatering_daily_data
            WHERE  data_date BETWEEN :f AND :t
        """), {"f": from_date, "t": to_date}).fetchone()
    except Exception:                                       # noqa: BLE001
        logger.warning("dewatering MTD unavailable", exc_info=True)
        return blank
    finally:
        pg.close()

    # No days entered is not the same as days entered that pumped nothing: the
    # first must reach the reality check as None so the row reads NO_DATA
    # instead of "achieved nought of a nought target".
    if not row.days:
        return blank
    return {
        "disp_plan": _f(row.disp_plan),
        "disp_act":  _f(row.disp_act),
        "pump_plan": _f(row.pump_plan),
        "pump_act":  _f(row.pump_act),
        "available": True,
    }


def _dewatering_daily_rows(db: Session, from_date: date,
                           to_date: date) -> list[dict]:
    """The last ten days, newest first. Empty when the platform DB is down."""
    pg = _minehub_session()
    if pg is None:
        return []
    try:
        rows = pg.execute(text("""
            SELECT data_date          AS date,
                   actual_disposal_m3 AS disp_act,
                   plan_disposal_m3   AS disp_plan,
                   closing_stock_m3   AS closing_stock,
                   actual_pump_hr     AS pump_act
            FROM   minehub.dewatering_daily_data
            WHERE  data_date BETWEEN :f AND :t
            ORDER  BY data_date DESC
            LIMIT  10
        """), {"f": from_date, "t": to_date}).fetchall()
    except Exception:                                       # noqa: BLE001
        logger.warning("dewatering daily rows unavailable", exc_info=True)
        return []
    finally:
        pg.close()

    # A half-entered day -- an opening and a seepage, no pump hours -- has no
    # disposal and no closing stock. round(None) raises, so such a day is
    # carried with the figures it has rather than taking the trend down.
    def _r(v, places=0):
        if v is None:
            return None
        return round(float(v), places) if places else round(float(v))

    return [
        {
            "date":          str(r.date),
            "disp_act":      _r(r.disp_act),
            "disp_plan":     _r(r.disp_plan),
            "closing_stock": _r(r.closing_stock),
            "pump_act":      _r(r.pump_act, 1),
        }
        for r in rows
    ]


# ── public: reality check (no LLM) ────────────────────────────

def compute_reality_check(
    db: Session, from_date: date, to_date: date
) -> RealityCheckResponse:
    first, last  = _month_bounds(to_date)
    total_days   = (last - first).days + 1
    elapsed      = (to_date - first).days + 1
    remaining    = (last - to_date).days
    cycle_pct    = round(elapsed / total_days * 100, 1)

    plans         = _ore_ob_full_month_plan(db, first, last)
    actuals       = _production_mtd(db, from_date, to_date)
    dew_full      = _dewatering_mtd(db, first, last)        # full month bounds — plan column
    dew           = _dewatering_mtd(db, from_date, to_date) # MTD range — actual column

    cob_plan      = _cob_full_month_plan(db, first, last)
    desp_plan     = _despatch_full_month_plan(db, first, last)
    desp_act      = _despatch_mtd_actual(db, from_date, to_date)

    plan_month_label = first.strftime("%b %Y")
    # Ore/OB are the daily plan summed over the month. The flag now means the
    # daily plan does not cover every day of the month -- the one case where
    # this is still a partial target rather than a full-month one.
    plan_fallback    = plans.get("source") != "daily_plan"

    def make_row(kpi, unit, plan, actual, source=None,
                 est_days=None) -> RealityCheckRow:
        if actual is None:
            return RealityCheckRow(
                kpi=kpi, unit=unit, plan=plan, actual=0,
                gap=plan, run_rate_per_day=None,
                required_per_day=None, uplift=None, verdict="NO_DATA",
                source=source, est_days=est_days,
            )
        gap = round(plan - actual, 1)
        rr  = round(actual / elapsed, 1) if elapsed > 0 else None

        # Already achieved — gap is zero or negative
        if gap <= 0:
            return RealityCheckRow(
                kpi=kpi, unit=unit, plan=round(plan, 0), actual=round(actual, 0),
                gap=gap, run_rate_per_day=rr,
                required_per_day=0.0, uplift=0.0, verdict="ACHIEVABLE",
                source=source, est_days=est_days,
            )

        req    = round(gap / remaining, 1) if remaining > 0 else None
        uplift = round(req / rr, 2)        if (rr and rr > 0 and req is not None) else None
        return RealityCheckRow(
            kpi=kpi, unit=unit, plan=round(plan, 0), actual=round(actual, 0),
            gap=gap, run_rate_per_day=rr,
            required_per_day=req if req and req > 0 else 0.0,
            uplift=uplift, verdict=_verdict(uplift),
            source=source, est_days=est_days,
        )

    rows = [
        make_row("Ore Production",   "MT",  plans["ore"],   actuals["ore"],
                 actuals["ore_source"], actuals["ore_est_days"]),
        make_row("OB Excavation",    "CuM", plans["ob"],    actuals["ob"],
                 actuals["ob_source"], actuals["ob_est_days"]),
        make_row("COB Production",   "MT",  cob_plan,       actuals["cob"],
                 actuals["cob_source"], actuals["cob_est_days"]),
        # Despatch has no estimate and needs none: the gate record is written
        # when the truck is weighed, not posted in arrears.
        make_row("Despatch",         "MT",  desp_plan,      desp_act),
        make_row("Water Disposal",   "M³",  dew_full["disp_plan"], dew["disp_act"]),
    ]

    return RealityCheckResponse(
        as_on=to_date, from_date=from_date, to_date=to_date,
        month_end=last, days_elapsed=elapsed,
        days_remaining=remaining, cycle_pct=cycle_pct,
        plan_month=plan_month_label, plan_fallback=plan_fallback,
        rows=rows,
    )


# ── daily production trend ────────────────────────────────────

def _production_daily_rows(db: Session, from_date: date, to_date: date) -> list[dict]:
    rows = sap_rows(db, text(f"""
        SELECT
            POSTING_DATE                                                          AS dt,
            -- Keyed on MATERIAL_NO, not MATERIAL_DESC. The description list here
            -- still carried '40-52%' + eight spaces + 'CHROME ORE' against
            -- the data's single space, so every MG posting was dropped from this
            -- trend: 11,520 of 19,982 MT for Aug 2026. The MTD query above was
            -- fixed for this earlier; this one was missed.
            SUM(CASE WHEN PLANT='1200' AND MATERIAL_NO IN (
                    '000000000025000001',
                    '000000000025000002',
                    '000000000025000003')      THEN ({PRODUCTION_QTY}) ELSE 0 END)  AS ore,
            SUM(CASE WHEN PLANT='1200' AND MATERIAL_DESC='OVERBURDEN'
                                               THEN ({PRODUCTION_QTY}) ELSE 0 END)  AS ob,
            SUM(CASE WHEN PLANT='1210' AND MATERIAL_DESC='CONCENTRATE WITH STD MOISTURE'
                                               THEN ({PRODUCTION_QTY}) ELSE 0 END)  AS cob
        FROM pp_production
        WHERE POSTING_DATE BETWEEN :f AND :t
        GROUP BY POSTING_DATE
        ORDER BY POSTING_DATE DESC
        LIMIT 12
    """), {"f": from_date, "t": to_date})

    # ── THE SAME FALLBACK AS THE MTD TOTAL, AND NOT OPTIONAL ───────────────
    # This trend is what the narrative reads the recent sequence off, and on
    # 18 November it reported "0 -> 0 -> 0 MT" for three days SAP had not yet
    # posted. Filling the total but not these rows would be worse than leaving
    # both alone: the trend would stop adding up to the figure printed above
    # it, and nobody reading the two together could tell which was wrong.
    #
    # A day with NEITHER a posting nor a typed figure keeps no row at all, as
    # before. There is nothing to stand in with, and a fabricated zero is the
    # thing this is fixing.
    # THE COVERED TEST IS THE SHARED ONE, NOT A NON-ZERO VALUE. This built its
    # own set from `v[key]` being truthy, which made a day SAP had posted as
    # nought look unanswered and let a typed figure argue with it -- the exact
    # thing "the estimate stands in, it does not compete" forbids. It also had
    # no settlement window, so a day SAP has finished with (16 November 2026,
    # 242 MT typed against no ore posting) would have been stood in for in
    # this trend for ever, while the total above it had long since settled.
    by_day = {r.dt: {"ore": _f(r.ore), "ob": _f(r.ob), "cob": _f(r.cob)}
              for r in rows}
    posted = est_actual.posted_days_by_material(db, from_date, to_date)
    fill = est_actual.fill_by_day(
        from_date, to_date,
        (est_actual.MAT_ORE, est_actual.MAT_OB, est_actual.MAT_COB), posted)
    _KEY = {est_actual.MAT_ORE: "ore", est_actual.MAT_OB: "ob",
            est_actual.MAT_COB: "cob"}
    for (d, material), q in fill.items():
        by_day.setdefault(d, {"ore": 0.0, "ob": 0.0, "cob": 0.0})
        by_day[d][_KEY[material]] = q

    return [
        {
            "date": str(d),
            "ore":  round(v["ore"]),
            "ob":   round(v["ob"]),
            "cob":  round(v["cob"]),
        }
        for d, v in sorted(by_day.items(), reverse=True)[:12]
    ]


def _equipment_summary(db: Session, mh: Session,
                       from_date: date, to_date: date) -> dict:
    """Excavator fleet BD hours, active count, and estimated lost ore MT.

    `db` is the shared MySQL, for the SAP breakdown notifications; `mh` is
    minehub, for the Technoton sensor feed.
    """
    try:
        days = (to_date - from_date).days + 1
        period_hrs = days * 24.0

        # EXCAVATORS ONLY, AND THE DENOMINATOR COUNTS THE SAME MACHINES.
        # This used to sum breakdown across every MINEAUTO object — tippers,
        # dozers, graders, drills, 34 machines in September — and then divide
        # by a hard-coded 7 excavators. With the hours under-reported that
        # produced a plausible-looking percentage; with them correct it gives
        # 11,044 hours against 5,040 and floors the figure at 0%. The roster is
        # now taken from services/oee.py, so the numerator and the denominator
        # are always the same machines.
        sap_eqs = [e["sap_eq"] for e in OEE_EXCAVATORS if e.get("sap_eq")]
        ph = ", ".join(f":x{i}" for i in range(len(sap_eqs)))
        where_exc = ("MAINTENANCE_PLANT = '1200' AND MAIN_WORK_CENTER = 'MINEAUTO'"
                     f" AND NOTIFICATION_TYPE = 'M2' AND EQUIPMENT IN ({ph})")
        bind_exc = {f"x{i}": e for i, e in enumerate(sap_eqs)}
        total_excavators = len(sap_eqs)

        # Selected by OVERLAP with the window and merged per machine — see
        # services/breakdown.py — so a breakdown still running from an earlier
        # month contributes the part falling inside this one, and a machine
        # carrying several open notifications is down once, not once per
        # fault.
        total_bd_hrs = round(bd.total_hours(
            db, key="EQUIPMENT", from_date=from_date, to_date=to_date,
            where=where_exc, bind=bind_exc), 1)
        _counts = bd.counts_by(
            db, key="EQUIPMENT", from_date=from_date, to_date=to_date,
            where=where_exc, bind=bind_exc)
        bd_events    = sum(c["events"] for c in _counts.values())
        bd_open      = sum(c["open"]   for c in _counts.values())
        fleet_avail  = round(max(0.0, (1 - total_bd_hrs / (total_excavators * period_hrs)) * 100), 1)             if total_excavators else 0.0

        # Enhancement #4: cost context — BD hours → estimated lost ore MT
        lost_ore_mt = round(total_bd_hrs * _FLEET_CAP_MT_PER_HR)

        # The sensor feed is in minehub, where it moved on 17 November 2026;
        # the breakdown notifications above are still in the shared MySQL. One
        # settled row per machine per day, so COUNT(DISTINCT) needs no guard
        # against the minute feed's 1440 rows.
        sensor_row = mh.execute(text("""
            SELECT COUNT(DISTINCT vehicle_desc) AS active
            FROM minehub.technoton_rest_equipment_utilization_daily
            WHERE report_date >= :f AND report_date < :t_next
              AND vehicle_desc LIKE '%Z AXIS%'
              AND EXTRACT(EPOCH FROM NULLIF(engine_hours, '')::interval) > 0
        """), {"f": from_date, "t_next": to_date + timedelta(days=1)}).fetchone()
        active_count = int(sensor_row.active or 0) if sensor_row else 0

        return {
            "total":           total_excavators,
            "active":          active_count,
            "bd_hrs":          total_bd_hrs,
            "bd_events":       bd_events,
            "fleet_avail_pct": fleet_avail,
            "lost_ore_mt":     lost_ore_mt,
        }
    except Exception:
        return {}


def _cob_quality_mtd(db: Session, from_date: date, to_date: date) -> dict:
    """MTD COB plant quality — Cr₂O₃ input/output grades and yield."""
    try:
        q_row = sap_one(db, text("""
            SELECT
                ROUND(AVG(CASE WHEN SHORT_TEXT = 'LOW GRADE ORE(-40%CR2O3)'
                               THEN RESULT END), 2) AS input_cr2o3,
                ROUND(AVG(CASE WHEN SHORT_TEXT = 'CONCENTRATE WITH STD MOISTURE'
                               THEN RESULT END), 2) AS output_cr2o3
            FROM pp_quality_inspection
            WHERE UPPER(SHORT_TEXT_INS_CHAR) = 'CR2O3'
              AND SHORT_TEXT IN ('LOW GRADE ORE(-40%CR2O3)', 'CONCENTRATE WITH STD MOISTURE')
              AND POSTING_DATE BETWEEN :f AND :t
        """), {"f": from_date, "t": to_date})

        p_row = sap_one(db, text(f"""
            SELECT
                SUM(CASE WHEN MATERIAL_DESC = 'LOW GRADE ORE(-40%CR2O3)'
                          THEN ({CONSUMPTION_QTY}) ELSE 0 END) AS feed,
                SUM(CASE WHEN MATERIAL_DESC = 'CONCENTRATE WITH STD MOISTURE'
                          THEN ({PRODUCTION_QTY}) ELSE 0 END) AS cob
            FROM pp_production
            WHERE PLANT = '1210'
              AND POSTING_DATE BETWEEN :f AND :t
        """), {"f": from_date, "t": to_date})

        feed = float(p_row.feed or 0)
        cob  = float(p_row.cob or 0)
        return {
            "input_cr2o3":  float(q_row.input_cr2o3  or 0) if q_row else None,
            "output_cr2o3": float(q_row.output_cr2o3 or 0) if q_row else None,
            "yield_pct":    round(cob / feed * 100, 2) if feed > 0 else None,
            "io_ratio":     round(feed / cob, 3) if cob > 0 else None,
            "feed_mt":      round(feed),
            "cob_mt":       round(cob),
        }
    except Exception:
        return {}


def _stock_snapshot(db: Session) -> dict:
    """Current ore + COB stock by grade, from the Stock section's own source.

    Was reading SAP mm_mb52_inventory_new, then IMOS `mines_stock`, and now
    `mines_stock_entry`. It has always delegated to the Stock section's own
    service rather than querying the source itself — otherwise the digest and
    the Stock panel would quote different figures on the same screen, and each
    change of source would have had to be made twice.

    Grades are HG, MG, LG, COB. There is no LUMP row in this source, so LUMP is
    no longer reported.
    """
    try:
        from app.services.stock import get_stock_position
        pos = get_stock_position(None)      # latest snapshot
        if not pos.get("has_data"):
            return {}
        result = {g["grade_key"]: g["mines"] for g in pos["grades"]}
        result["total"] = round(sum(result.values()), 2)
        return result
    except Exception:
        return {}


def _despatch_split_mtd(db: Session, from_date: date, to_date: date) -> dict:
    """MTD despatch BAL vs SUK split via CUSTOMERNO.

    Filter must match despatch.py's get_actuals_summary() exactly (same
    TRANSPORTER restriction) so Reality Check / AI Insights agree with the
    Despatch dashboard section's own numbers.
    """
    try:
        row = sap_one(db, text(f"""
            SELECT
                COALESCE(SUM(CASE WHEN z.CUSTOMERNO = 'BAL'       THEN z.NETWEIGHT END), 0) AS bal,
                COALESCE(SUM(CASE WHEN z.CUSTOMERNO = 'JABAMOYEE' THEN z.NETWEIGHT END), 0) AS suk,
                COALESCE(SUM(z.NETWEIGHT), 0)                                               AS total
            FROM (
                SELECT DELIVERYNO,
                       MAX(CUSTOMERNO) AS CUSTOMERNO,
                       MAX(CAST(NULLIF(TRIM(NETWEIGHT),'') AS DECIMAL(16,3)))  AS NETWEIGHT
                FROM zsd_outbound_despatch
                WHERE GATEOUTDATE BETWEEN :f AND :t
                  AND {DESPATCHED}
                  AND CUSTOMERNO IN ('BAL', 'JABAMOYEE')
                  AND (COALESCE(WEIGHBRIDGE, '') = :wb OR COALESCE(TRANSPORTER, '') LIKE :hauler)
                  AND {_ONE_TRUCK}
                GROUP BY DELIVERYNO
            ) z
        """), {"f": from_date, "t": to_date, **MINES_HAULIER_PARAMS})
        return {
            "bal":   round(float(row.bal   or 0), 1),
            "suk":   round(float(row.suk   or 0), 1),
            "total": round(float(row.total or 0), 1),
        }
    except Exception:
        return {}


# ── Enhancement #3: 7-day consecutive trend analysis ──────────

def _build_trend_signal(prod_rows: list[dict]) -> str:
    """
    Analyse up to 7 days of production (newest-first) for consecutive trends.
    Returns a multi-line trend summary for ore, OB, and COB.
    """
    if not prod_rows:
        return "Insufficient data for trend analysis."

    def _streak(values: list[int]) -> str:
        if len(values) < 2:
            return "single day"
        dirs = [
            "up"   if values[i] > values[i - 1] else
            "down" if values[i] < values[i - 1] else "flat"
            for i in range(1, len(values))
        ]
        if all(d == "up"   for d in dirs): return f"UP {len(dirs)} consecutive days"
        if all(d == "down" for d in dirs): return f"DOWN {len(dirs)} consecutive days"
        last2 = dirs[-2:] if len(dirs) >= 2 else dirs
        if all(d == "up"   for d in last2): return "recovering (up last 2 days)"
        if all(d == "down" for d in last2): return "declining (down last 2 days)"
        return "mixed"

    window   = prod_rows[:7]              # newest first
    ore_vals = [p["ore"] for p in reversed(window)]   # oldest→newest for streak calc
    ob_vals  = [p["ob"]  for p in reversed(window)]
    cob_vals = [p["cob"] for p in reversed(window)]

    ore_seq = " → ".join(str(v) for v in ore_vals)
    return "\n".join([
        f"Ore: {_streak(ore_vals)} — sequence: {ore_seq} MT",
        f"OB:  {_streak(ob_vals)}",
        f"COB: {_streak(cob_vals)}",
    ])


# ── Enhancement #1: Today vs Yesterday daily comparison ────────

def _shift_comparison(prod_rows: list[dict]) -> dict:
    """
    Compare today's and yesterday's production.
    pp_production only has POSTING_DATE (no shift timestamp), so daily totals
    are used as the best available proxy for shift-level performance.
    """
    if len(prod_rows) < 2:
        return {}
    today_row     = prod_rows[0]
    yesterday_row = prod_rows[1]
    return {
        "today_date":     today_row["date"],
        "yesterday_date": yesterday_row["date"],
        "today_ore":      today_row["ore"],
        "yesterday_ore":  yesterday_row["ore"],
        "today_ob":       today_row["ob"],
        "yesterday_ob":   yesterday_row["ob"],
        "today_cob":      today_row["cob"],
        "yesterday_cob":  yesterday_row["cob"],
        "ore_delta":      today_row["ore"] - yesterday_row["ore"],
        "ob_delta":       today_row["ob"]  - yesterday_row["ob"],
        "cob_delta":      today_row["cob"] - yesterday_row["cob"],
    }


# ── Enhancement #5: Revenue projection ────────────────────────

def _revenue_projection(
    desp_split: dict, desp_plan_mt: float, elapsed: int, total_days: int
) -> dict:
    """Project month-end despatch revenue at _ORE_PRICE_PER_MT."""
    mtd_total = desp_split.get("total", 0)
    if elapsed <= 0 or mtd_total <= 0:
        return {}
    daily_run_rate  = mtd_total / elapsed
    projected_total = round(daily_run_rate * total_days, 1)
    plan_rev_cr     = round(desp_plan_mt   * _ORE_PRICE_PER_MT / 1e7, 2)
    proj_rev_cr     = round(projected_total * _ORE_PRICE_PER_MT / 1e7, 2)
    mtd_rev_cr      = round(mtd_total      * _ORE_PRICE_PER_MT / 1e7, 2)
    return {
        "price_per_mt":     _ORE_PRICE_PER_MT,
        "mtd_revenue_cr":   mtd_rev_cr,
        "projected_mt":     projected_total,
        "projected_rev_cr": proj_rev_cr,
        "plan_rev_cr":      plan_rev_cr,
        "gap_vs_plan_cr":   round(plan_rev_cr - proj_rev_cr, 2),
        "gap_vs_plan_mt":   round(desp_plan_mt - projected_total, 1),
    }


# ── Enhancement #6: Cache helpers ─────────────────────────────

def get_cached_insights(cache_key: str) -> dict | None:
    """Try Redis first, fall back to in-memory cache."""
    try:
        import redis as redis_lib
        settings = get_settings()
        r = redis_lib.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password or None,
            decode_responses=True,
            socket_connect_timeout=1,
        )
        raw = r.get(cache_key)
        if raw:
            return json.loads(raw)
    except Exception:
        pass
    return _insights_cache.get(cache_key)


def set_cached_insights(cache_key: str, data: dict, ttl_seconds: int = 86400) -> None:
    """Store in Redis (if available) and in-memory fallback."""
    _insights_cache[cache_key] = data
    try:
        import redis as redis_lib
        settings = get_settings()
        r = redis_lib.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password or None,
            decode_responses=True,
            socket_connect_timeout=1,
        )
        r.setex(cache_key, ttl_seconds, json.dumps(data))
    except Exception:
        pass


# ── public: generate insights via the AI gateway ──────────────

# ── LLM failure classification ───────────────────────────────────────────────
# Moved to services/llm.py when the gateway became LiteLLM again, because
# Why-Why and the Six Sigma picker need the same sentences and were each
# producing their own. Re-exported here under its old name: the insights
# router imports it from this module and there is no reason to churn that.
classify_llm_error = llm.classify_llm_error


# ── the system prompt ────────────────────────────────────────────────────────
# WHY THIS IS A SYSTEM MESSAGE AND NOT THE TOP OF THE USER MESSAGE. It used to
# be one f-string: role, rules, every figure, and the output contract, sent as
# a single user turn. That works, but it puts the standing instructions and the
# day's numbers on the same footing, and the instructions are the half that
# must not bend. Split, the data arrives as data and this stays the brief.
#
# The split also makes the thing reviewable. A mine engineer can read what the
# model was told to do without scrolling through 50 lines of generated tables,
# and changing a rule no longer means editing a string that also interpolates
# nineteen values.
#
# WHAT IS DELIBERATELY IN HERE: the refusal to invent a number, the handling of
# a figure the database could not supply, the glossary, the benchmarks that
# turn a number into a verdict, and the exact output contract the parser needs.
# Everything in here is true of every run. Anything true of only today belongs
# in build_insights_context below.
INSIGHTS_SYSTEM_PROMPT = """\
You are the operational intelligence assistant to the Mine Manager at the
Kaliapani Chromite Mine, Balasore Alloys Limited, Sukinda Valley, Odisha. You
write the morning management briefing that the General Manager reads before the
production review meeting.

# HOW YOU HANDLE NUMBERS

This is the part that matters most. The briefing is acted on: a figure you get
wrong sends excavators to the wrong face.

1. Every number you write must appear in the DATA section of the user message,
   or be a difference, sum or percentage computed from numbers that do. Never
   estimate, never round to a "nicer" figure, and never carry a number over
   from what is typical at a chromite mine.
2. Copy units and scale exactly as given: ore in MT, overburden in CuM, water
   in cubic metres, money in ₹ Lakh or ₹ Crore as the data states it. Ore and
   OB are never added together -- they are different units.
3. When you compute something, the inputs must be visible in the data. If you
   say output is 12% below plan, both the output and the plan must be there.
4. A figure shown as N/A, unavailable, or missing is NOT zero. Say that it was
   not available and move on. Writing "0 MT" for a figure the database could
   not supply reports a shutdown that did not happen.
5. Dates are as given. Do not infer today's date, and do not describe a day as
   recent or as a weekend unless the data says so.
6. If the data genuinely does not support a section, say so in one plain
   sentence in that section. A short honest section beats a padded one, and an
   invented one is worse than both.

# HOW YOU WRITE

- Write in the register of a competent mine engineer briefing their superior:
  plain declarative sentences. Do NOT open with a salutation -- no "GM,", no
  "Sir", no "Good morning". The alert marker is followed immediately by the
  first fact.
- Lead every point with the figure, then the consequence. "Fleet availability
  is 62%, eleven points under the critical threshold, so..." -- not "It may be
  worth noting that availability appears somewhat low."
- No hedging where the data is clear, and no false confidence where it is not.
  "Closing stock has fallen four days running" if it has; "the trend over four
  days is mixed" if it is.
- No preamble, no restating these instructions, no sign-off, no offers of
  further analysis. The briefing begins with the first word of SECTION 1.
- Indian numbering for money (Lakh, Crore) because that is what the mine uses.
  Thousands separators on tonnages over 1,000.
- British spelling. No emoji anywhere except the three alert markers specified
  for SECTION 1.

# TERMINOLOGY YOU ARE EXPECTED TO USE CORRECTLY

- OB: Overburden, the waste rock removed to expose ore. Measured in CuM.
- ROM: Run of Mine, ore as excavated before any processing.
- COB: Concentrate of Beneficiation, the product of the COB plant.
- Cr₂O₃: chromium oxide, the grade that determines ore value.
- Cr:Fe: the chromium-to-iron ratio, a separate quality measure from grade.
- HG / MG / LG: high (>52% Cr₂O₃), medium (40-52%), low (<40%) grade ore.
- MTD: month to date. Uplift factor: the multiple of the current run-rate
  needed over the remaining days to still finish on plan.
- Dewatering: pumping groundwater out of the pit. A mine that stops dewatering
  stops mining, so it is a production constraint and not a utility matter.
- BAL / SUK: the two receiving plants. Despatch is split between them.
- Dashmesh, DVS, ATWA: the contractor agencies that excavate overburden.

# THE BENCHMARKS THAT TURN A NUMBER INTO A VERDICT

Apply these; do not invent others.

- Month-end feasibility: ACHIEVABLE at an uplift factor of 1.5x or less,
  STRETCH between 1.5x and 3.5x, NOT FEASIBLE above 3.5x.
- Excavator fleet availability: healthy above 85%, STRETCH 70-85%, CRITICAL
  below 70%.
- COB plant yield: healthy above 38%. COB output Cr₂O₃: healthy above 44%.
- A day more than 10% below the previous day is a concern worth naming.

# OUTPUT CONTRACT

Your entire reply is the six sections below, separated by the exact markers
shown. The markers are parsed by software: no heading, no blank line, no
commentary before the first marker or after the last section, and nothing
between a marker and the text it introduces. Do not use markdown headings.

---SECTION1---
MONTH-END FEASIBILITY NARRATIVE.
Begin with EXACTLY one of "⚠️ CRITICAL:", "✅ ON TRACK:" or "⚡ CAUTION:",
matching the Overall Alert Level in the data. That marker is the first thing in
your whole reply. Then 3-4 sentences for the GM: the overall outlook, the one
or two KPIs most at risk with their uplift factors, the direction of the
rolling 7-day ore trend (state UP, DOWN or mixed, and cite the consecutive-day
count and the sequence), and the single most important action. Name the days
elapsed and the days remaining.
---SECTION2---
CRITICAL OBSERVATIONS — DEWATERING.
Exactly 4 numbered points, each citing a specific date or figure from the
dewatering tables: disposal compliance trend, pump-hours compliance, the
closing-stock trajectory (rising or falling, over how many days), and any
single-day spike or drop worth explaining.
---SECTION3---
EQUIPMENT & COB PLANT STATUS.
Exactly 4 numbered points: fleet availability against the 85% benchmark;
breakdown impact in hours AND the estimated lost ore in MT; COB yield against
38%; output Cr₂O₃ against 44%. Name any trend that is heading the wrong way.
---SECTION4---
STOCK, DESPATCH & REVENUE.
Exactly 4 numbered points: whether total mine stock covers the remaining
despatch plan; the HG/MG/LG grade mix and what it implies; the BAL versus SUK
split and any concentration risk in it; and the month-end revenue projection
against plan, in ₹ Crore.
---SECTION5---
KEY RISKS & RECOMMENDED ACTIONS.
Exactly 4 items, each on one line, in exactly this form:
RISK: <the risk, including the number that makes it a risk> → ACTION: <one
concrete operational step somebody can take this week>
Each action names what is done and by whom or to what -- redeploy which
excavator, call which vendor, double-shift which activity. "Monitor closely"
is not an action.
---SECTION6---
TODAY VS YESTERDAY SNAPSHOT.
2-3 sentences comparing today's production with yesterday's. Give the absolute
figures for ore, OB and COB and the deltas. Flag it as a concern if today is
more than 10% below yesterday; note the momentum if it is above.
"""


def build_insights_context(db: Session, mh: Session,
                           from_date: date, to_date: date) -> str:
    """Everything the model is told, assembled from the database.

    Pulled out of generate_insights so the streaming path builds the identical
    prompt rather than a parallel one that could drift from it.

    The prompt does NOT grow with the date range: the daily-row queries are
    capped (LIMIT 12 on production, LIMIT 10 on dewatering, a 7-day trend
    window), so a five-month filter sends the same payload as a two-week one.
    Generation time is therefore a function of max_tokens, not of how much data
    the user selected — which is why a bigger window never made this slower and
    why the old 25s ceiling failed at every window size equally.
    """
    # ── gather data ──────────────────────────────────────────
    first, last = _month_bounds(to_date)
    total_days  = (last - first).days + 1
    elapsed     = (to_date - first).days + 1

    rc         = compute_reality_check(db, from_date, to_date)
    dew_rows   = _dewatering_daily_rows(db, from_date, to_date)
    dew_mtd    = _dewatering_mtd(db, from_date, to_date)
    prod_rows  = _production_daily_rows(db, from_date, to_date)
    equip      = _equipment_summary(db, mh, from_date, to_date)
    cob_qual   = _cob_quality_mtd(db, from_date, to_date)
    stock      = _stock_snapshot(db)
    desp_split = _despatch_split_mtd(db, from_date, to_date)

    # ── Enhancement #5: revenue projection ──────────────────
    desp_plan_mt = next((r.plan for r in rc.rows if r.kpi == "Despatch"), 0.0)
    rev          = _revenue_projection(desp_split, desp_plan_mt, elapsed, total_days)

    # ── Enhancement #2: alert level from verdicts ────────────
    verdicts = [r.verdict for r in rc.rows]
    if "NOT_FEASIBLE" in verdicts:
        alert_prefix = "⚠️ CRITICAL:"
    elif all(v in ("ACHIEVABLE", "NO_DATA") for v in verdicts):
        alert_prefix = "✅ ON TRACK:"
    else:
        alert_prefix = "⚡ CAUTION:"

    # ── Enhancement #3: 7-day consecutive trend ──────────────
    trend_signal = _build_trend_signal(prod_rows)
    avg_ore = round(sum(p["ore"] for p in prod_rows) / len(prod_rows)) if prod_rows else 0
    avg_ob  = round(sum(p["ob"]  for p in prod_rows) / len(prod_rows)) if prod_rows else 0

    # ── Enhancement #1: today vs yesterday ───────────────────
    shift_cmp = _shift_comparison(prod_rows)

    # ── build context tables ─────────────────────────────────
    rc_table_lines = [
        "| KPI | Plan | MTD Actual | Gap | Run-Rate/Day | Required/Day | Uplift | Verdict |",
        "|-----|------|-----------|-----|-------------|-------------|--------|---------|",
    ]
    for r in rc.rows:
        rc_table_lines.append(
            f"| {r.kpi} ({r.unit}) | {r.plan:,.0f} | {r.actual:,.0f} | "
            f"{r.gap:,.0f} | {r.run_rate_per_day or 'N/A'} | "
            f"{r.required_per_day or 'N/A'} | "
            f"{'%.1fx' % r.uplift if r.uplift is not None else 'N/A'} | {r.verdict} |"
        )

    dew_table_lines = [
        "| Date | Disposal Plan (M³) | Disposal Actual (M³) | Pump Hrs | Closing Stock (M³) |",
        "|------|--------------------|---------------------|----------|-------------------|",
    ]
    # A figure the mine has not filed is written as a dash, not as 0. The
    # model reads this table as fact and would otherwise report a day of no
    # pumping on a day that is simply half-entered.
    def _cell(v, comma=True):
        if v is None:
            return "—"
        return f"{v:,}" if comma else f"{v}"

    for d in dew_rows:
        dew_table_lines.append(
            f"| {d['date']} | {_cell(d['disp_plan'])} | {_cell(d['disp_act'])} | "
            f"{_cell(d['pump_act'], comma=False)} | {_cell(d['closing_stock'])} |"
        )
    if not dew_rows:
        dew_table_lines.append(
            "| — | — | — | — | — |   (no dewatering days in this window)")

    prod_table_lines = [
        "| Date | Ore (MT) | OB (CuM) | COB (MT) |",
        "|------|----------|----------|----------|",
    ]
    for p in prod_rows:
        prod_table_lines.append(
            f"| {p['date']} | {p['ore']:,} | {p['ob']:,} | {p['cob']:,} |"
        )

    disp_pct = (
        round(dew_mtd["disp_act"] / dew_mtd["disp_plan"] * 100, 1)
        if (dew_mtd["disp_plan"] and dew_mtd["disp_act"] is not None) else None
    )

    # THE WHOLE BLOCK, NOT THE FIGURES ONE BY ONE. When the platform database
    # is unreachable there is nothing true to say about dewatering, and a line
    # reading "0 M³ actual vs 0 M³ plan" would be read by the model as a mine
    # that pumped nothing — the one reading guaranteed to be wrong.
    if dew_mtd.get("available"):
        dew_status_lines = (
            f"- MTD Disposal: {dew_mtd['disp_act']:,.0f} M³ actual vs "
            f"{dew_mtd['disp_plan']:,.0f} M³ plan "
            f"({disp_pct if disp_pct is not None else 'N/A'}% compliance)\n"
            f"- MTD Pump Hours: {dew_mtd['pump_act']:.1f} hrs actual vs "
            f"{dew_mtd['pump_plan']:.1f} hrs plan"
        )
    else:
        dew_status_lines = (
            "- NOT AVAILABLE: the dewatering data could not be read for this "
            "window. Do not infer anything about pumping or water levels, and "
            "do not describe this as low or zero disposal."
        )

    # ── shift comparison block ────────────────────────────────
    if shift_cmp:
        ore_d = shift_cmp["ore_delta"]
        ob_d  = shift_cmp["ob_delta"]
        cob_d = shift_cmp["cob_delta"]
        shift_block = (
            f"TODAY ({shift_cmp['today_date']}):     Ore {shift_cmp['today_ore']:,} MT | "
            f"OB {shift_cmp['today_ob']:,} CuM | COB {shift_cmp['today_cob']:,} MT\n"
            f"YESTERDAY ({shift_cmp['yesterday_date']}): Ore {shift_cmp['yesterday_ore']:,} MT | "
            f"OB {shift_cmp['yesterday_ob']:,} CuM | COB {shift_cmp['yesterday_cob']:,} MT\n"
            f"DELTA: Ore {'+' if ore_d >= 0 else ''}{ore_d:,} MT | "
            f"OB {'+' if ob_d >= 0 else ''}{ob_d:,} CuM | "
            f"COB {'+' if cob_d >= 0 else ''}{cob_d:,} MT"
        )
    else:
        shift_block = "Insufficient daily data for comparison."

    # ── revenue block ─────────────────────────────────────────
    if rev:
        bal_pct = (
            round(desp_split.get("bal", 0) / desp_split.get("total", 1) * 100, 1)
            if desp_split.get("total") else 0
        )
        rev_block = (
            f"At ₹{_ORE_PRICE_PER_MT:,.0f}/MT Chrome Ore:\n"
            f"- MTD Revenue (actual despatch): ₹{rev['mtd_revenue_cr']} Cr\n"
            f"- Projected Month-End Despatch: {rev['projected_mt']:,.0f} MT → ₹{rev['projected_rev_cr']} Cr\n"
            f"- Plan Revenue: ₹{rev['plan_rev_cr']} Cr | Revenue Gap vs Plan: ₹{rev['gap_vs_plan_cr']} Cr "
            f"({rev['gap_vs_plan_mt']:+,.0f} MT vs plan)\n"
            f"- BAL Plant share: {bal_pct}% of total MTD despatch"
        )
    else:
        rev_block = "Revenue projection unavailable — insufficient despatch data."

    context = f"""## SITE CONTEXT
Mine: Kaliapani Chromite Mine, Sukinda Valley, Odisha
Operation: Open-cast chromite mining + beneficiation (COB plant)
Key OB vendors: Dashmesh, DVS, ATWA (contractor agencies for OB excavation)
Month reference plan: {rc.plan_month}{' (FALLBACK — current month plan not entered)' if rc.plan_fallback else ''}
Overall Alert Level: {alert_prefix}

## MONTH-END FEASIBILITY — AS ON {rc.as_on}
Cycle: {rc.days_elapsed} days elapsed · {rc.days_remaining} days remaining · {rc.cycle_pct}% of month gone · Month ends {rc.month_end}

{chr(10).join(rc_table_lines)}

Verdict: ACHIEVABLE ≤1.5× uplift · STRETCH 1.5–3.5× · NOT FEASIBLE >3.5×

## DAILY PRODUCTION TREND (last {len(prod_rows)} days, newest first)
Average over this window: Ore {avg_ore:,} MT/day · OB {avg_ob:,} CuM/day

### 7-DAY CONSECUTIVE TREND ANALYSIS
{trend_signal}

{chr(10).join(prod_table_lines)}

## DEWATERING STATUS (MTD)
{dew_status_lines}

## DAILY DEWATERING TREND (last {len(dew_rows)} days, newest first)
{chr(10).join(dew_table_lines)}

## EQUIPMENT — EXCAVATOR FLEET (MTD)
- Fleet: {equip.get('active', 'N/A')} of {equip.get('total', 7)} excavators active in period
- Fleet Availability: {equip.get('fleet_avail_pct', 'N/A')}%  (BD hours: {equip.get('bd_hrs', 0)} hrs across {equip.get('bd_events', 0)} breakdown events)
- Estimated Lost Ore due to Breakdowns: {equip.get('lost_ore_mt', 0):,} MT (at {_FLEET_CAP_MT_PER_HR:.0f} MT/hr benchmark per excavator)
- Note: ACHIEVABLE fleet availability benchmark = >85%; STRETCH = 70–85%; CRITICAL = <70%

## COB PLANT — QUALITY & PERFORMANCE (MTD)
- Feed processed: {cob_qual.get('feed_mt', 0):,} MT | COB produced: {cob_qual.get('cob_mt', 0):,} MT
- Yield: {cob_qual.get('yield_pct', 'N/A')}% | I/O Ratio: {cob_qual.get('io_ratio', 'N/A')}
- Input Cr₂O₃: {cob_qual.get('input_cr2o3', 'N/A')}% | Output Cr₂O₃: {cob_qual.get('output_cr2o3', 'N/A')}%
- Note: Healthy output Cr₂O₃ benchmark = >44%; yield benchmark = >38%

## STOCK POSITION (mine stock, IMOS entry — latest snapshot)
- HG (>52%): {stock.get('HG', 0):,.0f} MT | MG (40-52%): {stock.get('MG', 0):,.0f} MT | LG (<40%): {stock.get('LG', 0):,.0f} MT
- COB Concentrate: {stock.get('COB', 0):,.0f} MT
- Total Mine Stock: {stock.get('total', 0):,.0f} MT

## DESPATCH & REVENUE PROJECTION (MTD)
{rev_block}

## TODAY vs YESTERDAY PRODUCTION
{shift_block}

"""

    return context


# ── section markers the model is asked to emit ───────────────────────────────
_SECTION_MARKERS = [
    ("reality_check_narrative", "---SECTION1---", "---SECTION2---"),
    ("dewatering_observations", "---SECTION2---", "---SECTION3---"),
    ("equipment_cob_status",    "---SECTION3---", "---SECTION4---"),
    ("stock_despatch_summary",  "---SECTION4---", "---SECTION5---"),
    ("key_risks_and_actions",   "---SECTION5---", "---SECTION6---"),
    ("shift_snapshot",          "---SECTION6---", "---END---"),
]


def parse_insight_sections(raw: str) -> dict[str, str]:
    """Split the model's reply on its markers.

    Tolerates a missing trailing marker, which is what a partially streamed
    reply looks like: the last section simply runs to the end of what has
    arrived so far. That is what makes the same function usable for rendering
    mid-stream and for the finished result.
    """
    out: dict[str, str] = {}
    for key, start_m, end_m in _SECTION_MARKERS:
        start = raw.find(start_m)
        if start == -1:
            out[key] = ""
            continue
        start += len(start_m)
        end = raw.find(end_m, start)
        out[key] = (raw[start:end] if end != -1 else raw[start:]).strip()
    return out


def assemble_insights(raw: str, model: str) -> InsightsResponse:
    """The parsed reply as the response the UI already knows how to render."""
    sec = parse_insight_sections(raw)
    return InsightsResponse(
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        model_used=model,
        # Falling back to the whole reply keeps a mis-marked answer visible
        # rather than showing an empty card.
        reality_check_narrative=sec["reality_check_narrative"] or raw,
        dewatering_observations=sec["dewatering_observations"],
        equipment_cob_status=sec["equipment_cob_status"],
        stock_despatch_summary=sec["stock_despatch_summary"],
        key_risks_and_actions=sec["key_risks_and_actions"],
        shift_snapshot=sec["shift_snapshot"],
        cached=False,
    )



# ── streaming ────────────────────────────────────────────────────────────────
# WHY THIS EXISTS. The non-streaming call holds one HTTP request open for the
# whole job: ~10s of database work to build the prompt, then ~24s of generation.
# Any ceiling below that total fails, and the old one was 25s — which is why the
# panel errored on first load and worked on retry. Raising the ceiling only
# moves the cliff; on a shared GPU under contention the same job can take twice
# as long and fail again.
#
# Streaming removes the class of failure rather than widening it. Bytes leave
# the server continuously — a heartbeat during the database phase, then tokens —
# so no idle timeout anywhere in the chain (client, Next proxy, nginx) has an
# idle period to expire on. The reader also sees the first section at ~11s
# instead of a spinner for 34.
#
# Events, all newline-delimited SSE:
#   status    phase = gathering | generating           progress, no content
#   sections  the parsed sections so far               rendered as they arrive
#   done      the complete InsightsResponse            terminal, cached
#   error     a classified, human-readable failure     terminal
HEARTBEAT_SECONDS = 5.0
# How often the partially parsed sections are pushed. Every token would be
# needless traffic for text a person reads at a fraction of that rate.
SECTION_PUSH_SECONDS = 0.4


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"


async def stream_insights(
    db: Session, mh: Session, from_date: date, to_date: date,
    use_cache: bool = True,
) -> AsyncIterator[str]:
    """Generate insights as Server-Sent Events. Never raises into the response.

    Errors become an `error` event, because once a 200 and the first byte have
    gone out there is no status code left to change — a half-sent stream that
    dies silently looks to the browser exactly like a successful empty answer.
    """
    cache_key = f"insights:{to_date}"

    try:
        if use_cache:
            cached = get_cached_insights(cache_key)
            if cached:
                yield _sse("done", {**cached, "cached": True})
                return

        # ── phase 1: the prompt, which is ~10s of SQL ───────────────────────
        yield _sse("status", {"phase": "gathering"})
        loop = asyncio.get_running_loop()
        # Sync SQLAlchemy would block the event loop for those 10 seconds and
        # stall every other request on this worker, heartbeats included.
        task = loop.run_in_executor(
            None, build_insights_context, db, mh, from_date, to_date
        )
        while not task.done():
            done_set, _ = await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
            if not done_set:
                # A comment frame: keeps proxies from closing an idle connection
                # and is ignored by EventSource.
                yield ": keep-alive\n\n"
        context = await task

        # ── phase 2: generation ─────────────────────────────────────────────
        yield _sse("status", {"phase": "generating"})
        client = llm.aclient(
            # Per-read, not per-job: with tokens arriving this never trips, but
            # it still ends a genuinely dead connection rather than hanging.
            timeout=httpx.Timeout(180.0, connect=10.0, read=60.0),
        )
        stream = await client.chat.completions.create(
            model=llm.model(),
            messages=[
                {"role": "system", "content": INSIGHTS_SYSTEM_PROMPT},
                {"role": "user", "content": context},
            ],
            # Low, not zero. The figures and the verdicts are fixed by the
            # prompt; what varies is the wording, and a briefing that reads
            # identically every morning stops being read.
            temperature=0.2,
            reasoning_effort=llm.REASONING_EFFORT,
            # 8000, not the 2400 the Qwen deployment used: this model reasons
            # before it writes and max_tokens caps both. At 2400 the whole
            # budget went on reasoning and the panel rendered blank. See the
            # measurements in services/llm.py.
            max_tokens=8000,
            stream=True,
        )

        raw = ""
        last_push = 0.0
        async for chunk in stream:
            if not chunk.choices:
                continue
            piece = chunk.choices[0].delta.content or ""
            if not piece:
                continue
            raw += piece
            now = loop.time()
            if now - last_push >= SECTION_PUSH_SECONDS:
                last_push = now
                yield _sse("sections", parse_insight_sections(raw))

        if not raw.strip():
            # Not "try again". An empty body from a reasoning model almost
            # always means max_tokens was spent on the reasoning phase before
            # a single visible token -- retrying reproduces it exactly. Say
            # the thing that actually needs changing.
            yield _sse("error", {"detail":
                "The model returned no text. It reasons before it writes, and "
                "the token ceiling was reached during that phase, so nothing "
                "was left for the briefing. Raise max_tokens in "
                "services/insights.py, or lower reasoning_effort."})
            return

        result = assemble_insights(raw, llm.model())
        set_cached_insights(cache_key, result.model_dump(mode="json"))
        yield _sse("done", result.model_dump(mode="json"))

    except asyncio.CancelledError:
        # The reader navigated away. Nothing to report to nobody.
        raise
    except Exception as exc:
        logger.exception("insights stream failed")
        yield _sse("error", {"detail": classify_llm_error(exc)})

async def generate_insights(
    db: Session, mh: Session, from_date: date, to_date: date,
    use_cache: bool = True,
) -> InsightsResponse:

    # ── check cache first (Enhancement #6) ──────────────────
    cache_key = f"insights:{to_date}"
    if use_cache:
        cached = get_cached_insights(cache_key)
        if cached:
            return InsightsResponse(**{**cached, "cached": True})

    context = build_insights_context(db, mh, from_date, to_date)

    # ── call the AI gateway ───────────────────────────────────
    # 90s, not the module default: this path returns nothing until the whole
    # briefing is written, so the ceiling has to cover a full generation. The
    # streaming path above is the one a person waits on; this one serves the
    # 07:00 digest and the cache warm-up.
    client = llm.aclient(timeout=90.0)

    response = await client.chat.completions.create(
        model=llm.model(),
        messages=[
            {"role": "system", "content": INSIGHTS_SYSTEM_PROMPT},
            {"role": "user", "content": context},
        ],
        temperature=0.2,
        reasoning_effort=llm.REASONING_EFFORT,
        max_tokens=8000,   # see the streaming path above, and services/llm.py
    )

    raw = response.choices[0].message.content or ""

    # The streaming path has always checked this; this one never did, so a
    # starved or truncated reply became six empty sections that looked like a
    # quiet morning at the mine. It is not a quiet morning -- it is no answer.
    if not raw.strip():
        reason = response.choices[0].finish_reason
        raise RuntimeError(
            "The model returned no text (finish_reason="
            f"{reason!r}). It reasons before it writes, and on 'length' the "
            "token ceiling was reached during that phase. Raise max_tokens in "
            "services/insights.py, or lower reasoning_effort.")

    result = assemble_insights(raw, llm.model())

    # ── cache the result (Enhancement #6) ────────────────────
    set_cached_insights(cache_key, result.model_dump(mode="json"))

    return result
