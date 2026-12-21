"""
COB Plant Analysis service.
Sources:
  - pp_production          → feed / COB / tailings quantities (MT)
  - pp_quality_inspection  → input & output Cr₂O₃ %
  - minehub.cobp_sample_analysis → tailings Cr₂O₃ % and the lab feed moisture
                             (shift-level; moved off MySQL 18 Dec 2026)
  - mines_cobp_plan        → all plan values
"""
from datetime import date, timedelta
from sqlalchemy.orm import Session
from app.services.sap_source import sap_one, sap_rows
from sqlalchemy import text

# Feed is a goods ISSUE (261) and the outputs are RECEIPTS (101/531); both are
# net of their reversals. Previously these filtered to the receipt/issue type
# but never subtracted the correction, so Aug 2026 tailings read 2,484 MT
# against 2,360. See sap_movement.
from app.services.sap_movement import PRODUCTION_QTY, CONSUMPTION_QTY
from app.services.plan_source import plan_rows
from app.services import est_actual


# ── COB plant constants ───────────────────────────────────────
# The COB plant is SAP plant 1210. Quality rows for the same material also
# exist under plant 1200 (mines ROM sampling) at a materially different grade,
# so the plant filter is required — without it the mines stream contaminates
# the feed-grade average.
PLANT_COB = "1210"

# Match on MATERIAL_NO, not the description: material numbers are stable keys,
# whereas SHORT_TEXT / MATERIAL_DESC can be edited in SAP and would silently
# stop matching.
MAT_LG_ORE      = "000000000025000003"  # LOW GRADE ORE(-40%CR2O3)      → feed  (input)
MAT_CONCENTRATE = "000000000030000001"  # CONCENTRATE WITH STD MOISTURE → COB   (output)


def _date_spine(from_date: date, to_date: date) -> list:
    n = (to_date - from_date).days + 1
    return [from_date + timedelta(days=i) for i in range(n)]


def _f(v):
    return float(v) if v is not None else None


def _pct(a, b):
    if a is not None and b:   # allow a=0 (genuine zero production → 0%)
        return round(a / b * 100, 2)
    return None


def _avg(vals):
    clean = [v for v in vals if v is not None]
    return round(sum(clean) / len(clean), 3) if clean else None


# ── 1. Actuals from pp_production ─────────────────────────────
def _get_actuals(db: Session, from_date: date, to_date: date) -> dict:
    sql = text(f"""
        SELECT
            POSTING_DATE AS dt,
            SUM(CASE WHEN MATERIAL_DESC = 'LOW GRADE ORE(-40%CR2O3)'      THEN ({CONSUMPTION_QTY}) ELSE 0 END) AS feed_actual,
            SUM(CASE WHEN MATERIAL_DESC = 'CONCENTRATE WITH STD MOISTURE' THEN ({PRODUCTION_QTY})  ELSE 0 END) AS cob_actual,
            SUM(CASE WHEN MATERIAL_DESC = 'TAILINGS (+10% CR2O3)'         THEN ({PRODUCTION_QTY})  ELSE 0 END) AS tailings_actual
        FROM pp_production
        WHERE PLANT = '1210'
          AND POSTING_DATE BETWEEN :from_date AND :to_date
        GROUP BY POSTING_DATE
        ORDER BY POSTING_DATE
    """)
    rows = sap_rows(db, sql, {"from_date": from_date, "to_date": to_date})
    return {r.dt: dict(r._mapping) for r in rows}


# ── 2. Quality from pp_quality_inspection ─────────────────────
def _get_quality(db: Session, from_date: date, to_date: date) -> dict:
    """Input (feed) and output (concentrate) Cr₂O₃ % per day.

    Scoped to plant 1210 and keyed on MATERIAL_NO — see the constants above.
    Dated on QLT_START_DATE (identical to POSTING_DATE across every row in the
    table, and the column the plant reports against).
    """
    # MOISTURE COMES BACK WITH THE GRADE. The plant assays both characteristics
    # on the same lot, so one pass over the table carries them together rather
    # than paying a second round trip for a column that is always beside the
    # first. It is not shown on the COB screen; AMIRA needs it, because
    # contained chromium is computed on a dry basis and every assay here is
    # reported dry while every weighbridge figure is wet.
    sql = text("""
        SELECT
            QLT_START_DATE AS dt,
            ROUND(AVG(CASE WHEN MATERIAL_NO = :mat_lg   AND ch = 'CR2O3'
                           THEN RESULT END), 3) AS input_cr2o3,
            ROUND(AVG(CASE WHEN MATERIAL_NO = :mat_conc AND ch = 'CR2O3'
                           THEN RESULT END), 3) AS output_cr2o3,
            ROUND(AVG(CASE WHEN MATERIAL_NO = :mat_lg   AND ch = 'MOISTURE'
                           THEN RESULT END), 3) AS input_moisture,
            ROUND(AVG(CASE WHEN MATERIAL_NO = :mat_conc AND ch = 'MOISTURE'
                           THEN RESULT END), 3) AS output_moisture
        FROM (
            SELECT QLT_START_DATE, MATERIAL_NO, RESULT,
                   UPPER(SHORT_TEXT_INS_CHAR) AS ch
              FROM pp_quality_inspection
             WHERE PLANT       = :plant
               AND MATERIAL_NO IN (:mat_lg, :mat_conc)
               AND QLT_START_DATE BETWEEN :from_date AND :to_date
        ) q
        WHERE ch IN ('CR2O3', 'MOISTURE')
        GROUP BY QLT_START_DATE
        ORDER BY QLT_START_DATE
    """)
    rows = sap_rows(db, sql, {
        "plant":     PLANT_COB,
        "mat_lg":    MAT_LG_ORE,
        "mat_conc":  MAT_CONCENTRATE,
        "from_date": from_date,
        "to_date":   to_date,
    })
    return {r.dt: dict(r._mapping) for r in rows}


# ── The COB lab's own readings, now in minehub ───────────
# MOVED OFF MySQL ON 18 DECEMBER 2026. Both figures below came from
# balcorpdb.mines_cobp_sample_analysis until migration 235 gave the lab's
# shift analysis its own table and the year's history was seeded into it.
#
# WHY THIS OPENS ITS OWN SESSION. The `db` these callers are handed is the
# MySQL session -- get_cob_summary is reached from a router depending on
# get_db -- and MySQL cannot see `minehub` at all ("Unknown database
# 'minehub'"). The plan read below already solves it the same way, through
# plan_rows, and that is the pattern followed here.
#
# WHY IT DOES NOT DEGRADE QUIETLY. plan_session hands back None when minehub
# is unreachable, because a month nobody has planned yet is an ordinary
# thing. A missing feed moisture is not ordinary: AMIRA computes contained
# chromium from it, so an empty result would not blank the figure, it would
# MOVE it -- a wrong mass balance reported as a right one. This raises.
def _cob_lab_rows(sql, params: dict) -> list:
    from app.minehub_db import SessionLocal
    if SessionLocal is None:
        raise RuntimeError(
            "minehub is unreachable, so the COB lab's tailings grade and feed "
            "moisture cannot be read. Refusing to report a COB summary without "
            "them -- AMIRA's mass balance depends on the moisture.")
    db = SessionLocal()
    try:
        return db.execute(sql, params).fetchall()
    finally:
        db.close()


# ── 3. Tailings Cr₂O₃ from the COB lab ────────────────────
def _get_tailings_cr(from_date: date, to_date: date) -> dict:
    """The tailings grade per day, averaged across the day's shifts.

    A GENUINE ZERO IS A READING AND IS AVERAGED IN. Dropping zeros biases the
    average upward. The old varchar column could not tell a zero from a blank,
    so this filtered on TRIM(Cr2O3) <> '' to keep the one and lose the other;
    cr2o3_pct is NOT NULL here, so every row present is a reading and no
    filter is needed. Tailings record no FeO and no moisture -- the stream
    does not take them -- so nothing else is read.
    """
    sql = text("""
        SELECT prod_date AS dt,
               ROUND(AVG(cr2o3_pct), 3) AS tailings_cr2o3
          FROM minehub.cobp_sample_analysis
         WHERE stream_code = 'TAILING'
           AND prod_date BETWEEN :from_date AND :to_date
         GROUP BY prod_date
         ORDER BY prod_date
    """)
    rows = _cob_lab_rows(sql, {"from_date": from_date, "to_date": to_date})
    return {r.dt: dict(r._mapping) for r in rows}


# ── 3b. Feed moisture from the mine's own COB lab ─────────────
def _get_lab_feed_moisture(from_date: date, to_date: date) -> dict:
    """The feed's moisture per day, from the mine's lab rather than from SAP.

    WHY NOT SAP, WHICH ALSO HAS ONE. Because SAP's does not survive a mass
    balance. A beneficiation plant cannot create or destroy dry rock, so the
    dry mass of the feed must equal the dry mass of the concentrate plus the
    tailings. On April 2026:

        SAP feed moisture  8.27%  ->  dry in 4,392 vs dry out 4,155   5.4% out
        lab feed moisture 13.85%  ->  dry in 4,125 vs dry out 4,155   0.7% out

    The two sources disagree by about five points all year, and the lab is the
    one the mine's own accounting workbook uses. SAP's reading is not discarded
    -- it is still the system of record for the GRADE, which the two sources
    agree on to a tenth -- but for moisture the lab is what balances.

    NOT MEASURED IS NOW NULL, AND AVG SKIPS IT ON ITS OWN. The old varchar
    column wrote a literal '0' for a shift nobody sampled, so this had to
    exclude the blanks and the zeros by hand or an unsampled day would have
    averaged in as bone dry. moisture_pct is numeric and nullable: 889 of
    those zeros became NULL when the history was seeded, and AVG ignores
    them. A day where no shift was sampled yields NULL, exactly as before.

    THE MySQL EXCEPTION THIS USED TO CARRY IS SPENT. balcorpdb is being
    retired, and on 28 Nov 2026 the mine allowed this one column to go on
    reading it because the COB screen beside it read the same table anyway.
    Migration 235 ended that: the lab files its analysis into minehub and the
    history came with it, so neither figure touches MySQL now.
    """
    sql = text("""
        SELECT prod_date AS dt,
               ROUND(AVG(moisture_pct), 3) AS feed_moisture_lab
          FROM minehub.cobp_sample_analysis
         WHERE stream_code = 'FEED'
           AND prod_date BETWEEN :from_date AND :to_date
         GROUP BY prod_date
         ORDER BY prod_date
    """)
    rows = _cob_lab_rows(sql, {"from_date": from_date, "to_date": to_date})
    return {r.dt: dict(r._mapping) for r in rows}


# ── 4. Plan from mines_cobp_plan ──────────────────────────────
def _get_plan(db: Session, from_date: date, to_date: date) -> dict:
    sql = text("""
        SELECT
            Plan_date                   AS dt,
            Feed_qty                    AS feed_plan,
            Concentrate_qty             AS cob_plan,
            Tailings_qty                AS tailings_plan,
            Weight_recovery             AS yield_plan,
            Planned_running_hr          AS running_hr_plan,
            Feed_grade_Cr2O3            AS input_cr2o3_plan,
            Concentrate_grade_Cr2O3     AS output_cr2o3_plan,
            Tailings_grade_Cr2O3        AS tailings_cr2o3_plan
        FROM minehub.cobp_plan
        WHERE Plan_date BETWEEN :from_date AND :to_date
        ORDER BY Plan_date
    """)
    rows = plan_rows(sql, {"from_date": from_date, "to_date": to_date})
    return {r.dt: dict(r._mapping) for r in rows}


# ── 5. Main aggregation ───────────────────────────────────────
def get_cob_summary(db: Session, from_date: date, to_date: date) -> dict:
    actuals    = _get_actuals(db, from_date, to_date)
    quality    = _get_quality(db, from_date, to_date)
    tailings_q = _get_tailings_cr(from_date, to_date)
    lab_moist  = _get_lab_feed_moisture(from_date, to_date)
    plan       = _get_plan(db, from_date, to_date)

    all_dates = _date_spine(from_date, to_date)

    rows = []
    for dt in all_dates:
        a  = actuals.get(dt, {})
        q  = quality.get(dt, {})
        tc = tailings_q.get(dt, {})
        lm = lab_moist.get(dt, {})
        p  = plan.get(dt, {})

        feed     = _f(a.get("feed_actual"))
        cob      = _f(a.get("cob_actual"))
        tailings = _f(a.get("tailings_actual"))

        rows.append({
            "date":             dt,
            "feed_actual":      feed,
            "cob_actual":       cob,
            "tailings_actual":  tailings,
            "yield_pct":        _pct(cob,  feed),
            "io_ratio":         round(feed / cob, 3) if (feed is not None and cob) else None,
            "input_cr2o3":      _f(q.get("input_cr2o3")),
            "output_cr2o3":     _f(q.get("output_cr2o3")),
            # Read by AMIRA, which cannot compute contained chromium without
            # them. Not drawn on the COB screen.
            "input_moisture":   _f(q.get("input_moisture")),
            "output_moisture":  _f(q.get("output_moisture")),
            # The mine lab's feed moisture. AMIRA uses this one, not SAP's --
            # see _get_lab_feed_moisture for the mass balance that decides it.
            "feed_moisture_lab": _f(lm.get("feed_moisture_lab")),
            "tailings_cr2o3":   _f(tc.get("tailings_cr2o3")),
            "feed_plan":        _f(p.get("feed_plan")),
            "cob_plan":         _f(p.get("cob_plan")),
            "tailings_plan":    _f(p.get("tailings_plan")),
            "yield_plan":       _f(p.get("yield_plan")),
            "running_hr_plan":  _f(p.get("running_hr_plan")),
            "input_cr2o3_plan": _f(p.get("input_cr2o3_plan")),
            "output_cr2o3_plan":_f(p.get("output_cr2o3_plan")),
        })

    # ── The mine's own concentrate figure, where SAP has not posted ───
    # The rule the Executive Summary follows, from est_actual. Without it
    # this card read 560 MT of concentrate for 1-10 December 2026 against
    # the Executive Summary's 621, the 61 MT being the 10th.
    #
    # ONLY THE CONCENTRATE IS FILLED, BECAUSE ONLY THE CONCENTRATE IS TYPED.
    # prev_day_actual holds COB and no plant feed, so a filled day has an
    # output and no input. Yield and the input/output ratio are therefore
    # computed over the POSTED days alone -- adding concentrate to the
    # numerator while the denominator stayed at SAP's feed would have lifted
    # the month's yield every time SAP ran a day late, which is the kind of
    # drift nobody questions because it moves the figure the right way.
    posted = est_actual.posted_days_by_material(db, from_date, to_date)
    cob_days = posted[est_actual.MAT_COB]
    cob_fill = est_actual.fill_by_day(from_date, to_date, (est_actual.MAT_COB,),
                                      posted)
    for r in rows:
        if r["date"] in cob_days:
            r["cob_source"] = "sap"
            continue
        q = cob_fill.get((r["date"], est_actual.MAT_COB))
        r["cob_source"] = "manual" if q is not None else None
        if q is not None:
            r["cob_actual"] = q
            # The day has no feed, so neither derived figure is computable.
            r["yield_pct"] = None
            r["io_ratio"] = None

    # ── MTD quantities ────────────────────────────────────────
    mtd_feed     = sum(r["feed_actual"]    or 0 for r in rows)
    mtd_cob      = sum(r["cob_actual"]     or 0 for r in rows)
    mtd_tailings = sum(r["tailings_actual"] or 0 for r in rows)
    mtd_feed_p   = sum(r["feed_plan"]      or 0 for r in rows)
    mtd_cob_p    = sum(r["cob_plan"]       or 0 for r in rows)
    mtd_tail_p   = sum(r["tailings_plan"]  or 0 for r in rows)

    # ── MTD derived ───────────────────────────────────────────
    # Posted days only — see the note above the fill.
    _posted      = [r for r in rows if r.get("cob_source") != "manual"]
    _pf          = sum(r["feed_actual"] or 0 for r in _posted)
    _pc          = sum(r["cob_actual"]  or 0 for r in _posted)
    mtd_yield     = _pct(_pc, _pf)
    mtd_yield_p   = _pct(mtd_cob_p, mtd_feed_p)
    mtd_io        = round(_pf / _pc, 3) if _pc else None

    # ── Quality averages (exclude nulls) ──────────────────────
    avg_in_cr   = _avg([r["input_cr2o3"]    for r in rows])
    avg_out_cr  = _avg([r["output_cr2o3"]   for r in rows])
    avg_tail_cr = _avg([r["tailings_cr2o3"] for r in rows])

    return {
        "from_date":           from_date,
        "to_date":             to_date,
        "rows":                rows,
        "mtd_feed_actual":     round(mtd_feed, 2),
        "mtd_feed_plan":       round(mtd_feed_p, 2),
        "mtd_cob_actual":      round(mtd_cob, 2),
        # THE SAME FIGURE WITH NOTHING STOOD IN -- SAP's postings alone.
        # The card above wants the filled total, because it is reported beside
        # the Executive Summary and the two must agree. A MASS BALANCE WANTS
        # THIS ONE: prev_day_actual carries concentrate and no plant feed, so
        # a filled day puts an output into the balance that no input accounts
        # for, and the difference comes out as a loss nobody can trace. AMIRA
        # reads this field for exactly that reason.
        "mtd_cob_actual_posted": round(_pc, 2),
        "mtd_cob_plan":        round(mtd_cob_p, 2),
        "mtd_tailings_actual": round(mtd_tailings, 2),
        "mtd_tailings_plan":   round(mtd_tail_p, 2),
        "mtd_yield_pct":       mtd_yield,
        "mtd_yield_plan":      mtd_yield_p,
        "mtd_io_ratio":        mtd_io,
        "avg_input_cr2o3":     avg_in_cr,
        "avg_output_cr2o3":    avg_out_cr,
        "avg_tailings_cr2o3":  avg_tail_cr,
    }
