"""
Production router — Ore, OB, COB KPI endpoints.
All endpoints accept ?from_date=YYYY-MM-DD&to_date=YYYY-MM-DD
"""
from datetime import date
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.production import (ProductionSummary, ProductionDaywise, GradeBreakdown,
                                    KpiCard, RehandlingDaywise, OreGradeResponse)
from app.services import production as svc
from app.services import desilting_plan
from app.services.ore_grade import get_ore_grade_weighted

router = APIRouter()


def _f0(v) -> float:
    """Coerce SQL NULL (None) → 0.0 so Pydantic float fields never see None."""
    return float(v or 0)


# ── GET /api/production/summary ───────────────────────────────
@router.get("/summary", response_model=ProductionSummary, summary="Production KPI summary")
def production_summary(
    from_date: date = Query(default=None, description="Start date YYYY-MM-DD"),
    to_date:   date = Query(default=None, description="End date   YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """
    Returns today + MTD totals vs plan for Ore, OB, COB.
    If no dates provided, defaults to current month.
    """
    today     = date.today()
    if not from_date:
        from_date = today.replace(day=1)
    if not to_date:
        to_date = today

    # TD data — use to_date (last day of selected range)
    td_actual = svc.get_today_actuals(db, to_date)
    td_plan   = svc.get_today_plan(db, to_date)

    # MTD totals
    mtd = svc.get_mtd_totals(db, from_date, to_date)

    # One read for both the day and the month — see the de_silt card below.
    # The actuals are fetched once each too: the card asked for each of them
    # twice, once for the figure and once inside its own percentage.
    silt_plan = desilting_plan.plan_for(from_date, to_date)
    silt_plan_mtd = round(sum(silt_plan.values()), 3) if silt_plan else None
    # One read for the whole range: the day is picked out of the same map the
    # month is summed from, so the two can never disagree about a day.
    silt = svc.get_desilt_filled(from_date, to_date)
    silt_td, silt_mtd = silt["td"], silt["mtd"]

    def pct(a, p):
        return round(a / p * 100, 1) if p and p != 0 and a is not None else None

    return ProductionSummary(
        as_on     = today,
        from_date = from_date,
        to_date   = to_date,
        ore = KpiCard(
            today_actual = svc._f(td_actual.get("ore_total")),
            today_plan   = td_plan.get("ore_plan"),
            today_pct    = pct(svc._f(td_actual.get("ore_total")) or 0, td_plan.get("ore_plan")),
            mtd_actual   = mtd["ore_actual"],
            mtd_plan     = mtd["ore_plan"],
            mtd_pct      = pct(mtd["ore_actual"], mtd["ore_plan"]),
            unit         = "MT",
            hg_actual    = mtd["hg_actual"],
            mg_actual    = mtd["mg_actual"],
            lg_actual    = mtd["lg_actual"],
            hg_plan      = mtd["hg_plan"],
            mg_plan      = mtd["mg_plan"],
            lg_plan      = mtd["lg_plan"],
        ),
        ob = KpiCard(
            today_actual = svc._f(td_actual.get("ob_qty")),
            today_plan   = td_plan.get("ob_plan"),
            today_pct    = pct(svc._f(td_actual.get("ob_qty")) or 0, td_plan.get("ob_plan")),
            mtd_actual   = mtd["ob_actual"],
            mtd_plan     = mtd["ob_plan"],
            mtd_pct      = pct(mtd["ob_actual"], mtd["ob_plan"]),
            unit         = "CuM",
        ),
        cob = KpiCard(
            today_actual = svc._f(td_actual.get("cob_qty")),
            today_plan   = td_plan.get("cob_plan"),
            today_pct    = pct(svc._f(td_actual.get("cob_qty")) or 0, td_plan.get("cob_plan")),
            mtd_actual   = mtd["cob_actual"],
            mtd_plan     = mtd["cob_plan"],
            mtd_pct      = pct(mtd["cob_actual"], mtd["cob_plan"]),
            unit         = "MT",
        ),
        # DE-SILTING TAKES BOTH ITS NUMBERS FROM POSTGRES, neither from
        # balcorpdb. The plan is uploaded a month at a time into
        # minehub.desilting_plan and read as a {date: CuM} map. The actual is
        # the IMOS feed topped up, day by day, from the figure the mine types
        # into the MIS variance form -- see svc.get_desilt_filled. Before that
        # top-up this card read the feed alone, and when the feed stopped on
        # 4 November it showed a dash through all of December while the
        # Executive Summary, which already topped up, showed 1,192 CuM.
        #
        # A month nobody has uploaded -- and a Postgres that cannot be reached
        # -- still leaves these None, which is the blank the card has always
        # carried when there is genuinely nothing to show.
        de_silt = KpiCard(
            today_actual = silt_td,
            today_plan   = silt_plan.get(to_date),
            # NOT `actual or 0`: the actual is None both when no de-silting was
            # done and when neither source has filed the day, so a 0% here
            # would report a failed day against a figure that may simply be
            # late. No actual, no achievement — the same rule the Executive
            # Summary's de-silting row follows.
            today_pct    = pct(silt_td, silt_plan.get(to_date)),
            mtd_actual   = silt_mtd,
            mtd_plan     = silt_plan_mtd,
            mtd_pct      = pct(silt_mtd, silt_plan_mtd),
            unit         = "CuM",
            actual_source = silt["source"],
        ),
    )


# ── GET /api/production/daywise ───────────────────────────────
@router.get("/daywise", response_model=ProductionDaywise, summary="Day-wise production plan vs actual")
def production_daywise(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
):
    today = date.today()
    if not from_date:
        from_date = today.replace(day=1)
    if not to_date:
        to_date = today

    rows = svc.get_production_daywise(db, from_date, to_date)
    mtd  = svc.get_mtd_totals(db, from_date, to_date)

    return ProductionDaywise(
        from_date      = from_date,
        to_date        = to_date,
        rows           = rows,
        mtd_ore_actual = _f0(mtd["ore_actual"]),
        mtd_ore_plan   = _f0(mtd["ore_plan"]),
        mtd_ob_actual  = _f0(mtd["ob_actual"]),
        mtd_ob_plan    = _f0(mtd["ob_plan"]),
        mtd_cob_actual = _f0(mtd["cob_actual"]),
        mtd_cob_plan   = _f0(mtd["cob_plan"]),
        mtd_hg         = _f0(mtd["hg_actual"]),
        mtd_mg         = _f0(mtd["mg_actual"]),
        mtd_lg         = _f0(mtd["lg_actual"]),
    )


# ── GET /api/production/grade ─────────────────────────────────
@router.get("/grade", response_model=GradeBreakdown, summary="Grade-wise ore breakdown HG/MG/LG")
def production_grade(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
):
    today = date.today()
    if not from_date:
        from_date = today.replace(day=1)
    if not to_date:
        to_date = today

    rows = svc.get_production_daywise(db, from_date, to_date)
    mtd  = svc.get_mtd_totals(db, from_date, to_date)

    grade_rows = [
        {
            "date":      r["date"],
            "hg_actual": r["ore_hg"],
            "mg_actual": r["ore_mg"],
            "lg_actual": r["ore_lg"],
            "hg_plan":   r["hg_plan"],
            "mg_plan":   r["mg_plan"],
            "lg_plan":   r["lg_plan"],
            "total":     r["ore_actual"],
        }
        for r in rows
    ]

    return GradeBreakdown(
        from_date  = from_date,
        to_date    = to_date,
        rows       = grade_rows,
        mtd_hg     = _f0(mtd["hg_actual"]),
        mtd_mg     = _f0(mtd["mg_actual"]),
        mtd_lg     = _f0(mtd["lg_actual"]),
        mtd_total  = _f0(mtd["ore_actual"]),
    )


# ── GET /api/production/rehandling-daywise ────────────────────
@router.get("/rehandling-daywise", response_model=RehandlingDaywise, summary="Day-wise excavation re-handling (MINE_EXV)")
def rehandling_daywise(
    from_date: date = Query(default=None),
    to_date:   date = Query(default=None),
    db: Session = Depends(get_db),
):
    today = date.today()
    if not from_date:
        from_date = today.replace(day=1)
    if not to_date:
        to_date = today

    rows = svc.get_rehandling_daywise(db, from_date, to_date)
    mtd  = svc.get_rehandling_mtd(db, from_date, to_date)

    return RehandlingDaywise(
        from_date  = from_date,
        to_date    = to_date,
        rows       = rows,
        mtd_total  = mtd,
    )


# ── GET /api/production/ore-grade ─────────────────────────────
@router.get(
    "/ore-grade",
    response_model=OreGradeResponse,
    summary="Grade-wise weighted average Cr2O3 of ore production",
)
def ore_grade_weighted(
    from_date: date = Query(default=None, description="Start date YYYY-MM-DD"),
    to_date:   date = Query(default=None, description="End date   YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """Weighted Avg Cr2O3 = SUM(RESULT x ACTUAL_LOT_QUANTITY) / SUM(ACTUAL_LOT_QUANTITY),
    from pp_quality_inspection at plant 1200, storage location ROM1."""
    today = date.today()
    if not from_date:
        from_date = today.replace(day=1)
    if not to_date:
        to_date = today
    return OreGradeResponse(**get_ore_grade_weighted(db, from_date, to_date))
