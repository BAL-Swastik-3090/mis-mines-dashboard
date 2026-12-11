from pydantic import BaseModel
from datetime import date
from typing import Optional


# ── Single KPI value ─────────────────────────────────────────
class KpiCard(BaseModel):
    today_actual:   Optional[float] = None
    today_plan:     Optional[float] = None
    today_pct:      Optional[float] = None   # actual/plan × 100
    mtd_actual:     Optional[float] = None
    mtd_plan:       Optional[float] = None
    mtd_pct:        Optional[float] = None
    unit:           str
    #: Where the actual came from: 'IMOS', 'Entry' or 'IMOS+Entry'. Only the
    #: de-silting card sets it, because only it has two sources. The card
    #: labelled itself IMOS from a hardcoded string, which stayed IMOS even
    #: once the figure was one somebody had typed.
    actual_source:  Optional[str] = None
    # Grade breakdown — only populated for the Ore card.
    # The plan split comes from the same daily table as mtd_plan, so
    # hg_plan + mg_plan + lg_plan foots to mtd_plan.
    hg_actual:      Optional[float] = None
    mg_actual:      Optional[float] = None
    lg_actual:      Optional[float] = None
    hg_plan:        Optional[float] = None
    mg_plan:        Optional[float] = None
    lg_plan:        Optional[float] = None


# ── Production summary (all KPIs in one response) ─────────────
class ProductionSummary(BaseModel):
    as_on:      date
    from_date:  date
    to_date:    date
    ore:        KpiCard
    ob:         KpiCard
    cob:        KpiCard
    de_silt:    KpiCard   # will be null until table info provided


# ── Day-wise row (for charts + summary table) ────────────────
class ProductionDayRow(BaseModel):
    # KEEP THE THREE *_source FIELDS DECLARED. response_model drops any key
    # this class does not name, silently, so leaving them out would strip the
    # labels off the wire while the service went on computing them -- and the
    # screen would show the mine's own estimate as though SAP had posted it.
    # "sap" = SAP posted that day; "manual" = the mine's own figure standing
    # in because SAP has not reached the day yet; None = no figure at all.
    date:           date
    # Ore
    ore_actual:     Optional[float] = None
    ore_source:     Optional[str] = None
    ore_plan:       Optional[float] = None
    ore_hg:         Optional[float] = None
    ore_mg:         Optional[float] = None
    ore_lg:         Optional[float] = None
    # OB
    ob_actual:      Optional[float] = None
    ob_source:      Optional[str] = None
    ob_plan:        Optional[float] = None
    # COB
    cob_actual:     Optional[float] = None
    cob_source:     Optional[str] = None
    cob_plan:       Optional[float] = None
    # De-silt (pending)
    silt_actual:    Optional[float] = None
    silt_plan:      Optional[float] = None


# ── Day-wise response wrapper ────────────────────────────────
class ProductionDaywise(BaseModel):
    from_date:  date
    to_date:    date
    rows:       list[ProductionDayRow]
    # MTD totals — default 0.0 so empty date ranges never crash
    mtd_ore_actual: float = 0.0
    mtd_ore_plan:   float = 0.0
    mtd_ob_actual:  float = 0.0
    mtd_ob_plan:    float = 0.0
    mtd_cob_actual: float = 0.0
    mtd_cob_plan:   float = 0.0
    # Grade MTD
    mtd_hg:         float = 0.0
    mtd_mg:         float = 0.0
    mtd_lg:         float = 0.0


# ── Grade breakdown for charts ────────────────────────────────
class GradeDayRow(BaseModel):
    date:       date
    hg_actual:  Optional[float] = None
    mg_actual:  Optional[float] = None
    lg_actual:  Optional[float] = None
    hg_plan:    Optional[float] = None
    mg_plan:    Optional[float] = None
    lg_plan:    Optional[float] = None
    total:      Optional[float] = None


class GradeBreakdown(BaseModel):
    from_date:  date
    to_date:    date
    rows:       list[GradeDayRow]
    mtd_hg:     float = 0.0
    mtd_mg:     float = 0.0
    mtd_lg:     float = 0.0
    mtd_total:  float = 0.0


# ── Re-handling excavation (pp_prod_order_confirmation · MINE_EXV) ──
class RehandlingDayRow(BaseModel):
    date:     date
    total_m3: Optional[float] = None


class RehandlingDaywise(BaseModel):
    from_date:  date
    to_date:    date
    rows:       list[RehandlingDayRow]
    mtd_total:  float = 0.0


# ── Grade-wise weighted average Cr2O3 ─────────────────────────
class OreGradeDetail(BaseModel):
    grade_key:   str              # "HG" | "MG" | "LG"
    grade_label: str
    qty:         float = 0.0      # TO
    cr2o3:       Optional[float] = None   # None when that grade has no lots


class OreGradePeriodDetail(OreGradeDetail):
    share_pct: float = 0.0


class OreGradeDayRow(BaseModel):
    date:        str
    total_qty:   float = 0.0
    # None, not 0 — a day with no inspection is a gap in the line. Zero would
    # read as ore assaying at 0% Cr2O3.
    weighted_cr: Optional[float] = None
    lots:        int = 0
    grades:      list[OreGradeDetail] = []


class OreGradeResponse(BaseModel):
    from_date: str
    to_date:   str
    rows:      list[OreGradeDayRow]
    period_weighted_cr: Optional[float] = None
    period_total_qty:   float = 0.0
    days_with_data:     int = 0
    days_in_period:     int = 0
    period_grades:      list[OreGradePeriodDetail] = []
    source:             str = ""
