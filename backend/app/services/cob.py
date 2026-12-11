"""
COB Plant Analysis service.
Sources:
  - pp_production          → feed / COB / tailings quantities (MT)
  - pp_quality_inspection  → input & output Cr₂O₃ %
  - mines_cobp_sample_analysis → tailings Cr₂O₃ % (shift-level, VARCHAR)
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


# ── 3. Tailings Cr₂O₃ from mines_cobp_sample_analysis ────────
def _get_tailings_cr(db: Session, from_date: date, to_date: date) -> dict:
    # Cr2O3 is VARCHAR — cast after filtering out empty strings only;
    # genuine '0' readings are included (excluding them biases the average upward)
    sql = text("""
        SELECT
            Prod_date AS dt,
            ROUND(AVG(
                CASE
                    WHEN TRIM(Cr2O3) != ''
                    THEN CAST(Cr2O3 AS DECIMAL(8,3))
                END
            ), 3) AS tailings_cr2o3
        FROM mines_cobp_sample_analysis
        WHERE Sampling_Type = 'C.tailing'
          AND Prod_date BETWEEN :from_date AND :to_date
        GROUP BY Prod_date
        ORDER BY Prod_date
    """)
    rows = db.execute(sql, {"from_date": from_date, "to_date": to_date}).fetchall()
    return {r.dt: dict(r._mapping) for r in rows}


# ── 3b. Feed moisture from the mine's own COB lab ─────────────
def _get_lab_feed_moisture(db: Session, from_date: date, to_date: date) -> dict:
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

    Cr2O3 and moisture are VARCHAR here. Blank means not measured; a literal
    zero also means not measured, which is why both are excluded rather than
    averaged in as a very dry sample. Concentrate and tailings moisture are
    zero on almost every row in this table and are not read from it at all.

    ── THIS IS A SANCTIONED MySQL DEPENDENCY. DO NOT "FIX" IT. ────────────────
    balcorpdb is being retired and the standing rule is that nothing new may
    depend on it. The mine made this one an exception on 28 Nov 2026: the COB
    Plant section on the MIS dashboard already reads this same table for the
    tailings grade, so the screen is no better off if AMIRA alone avoids it,
    and the alternative -- SAP's own feed moisture -- is the figure that fails
    the mass balance.

    It is ONE COLUMN behind ONE filter: `moistures` where Sampling_Type =
    'Feed'. When the table moves to minehub, this function is the only thing
    that has to follow it, and nothing above it changes.
    """
    sql = text("""
        SELECT Prod_date AS dt,
               ROUND(AVG(
                   CASE WHEN TRIM(COALESCE(moistures, '')) <> ''
                         AND moistures + 0 > 0
                        THEN moistures + 0 END
               ), 3) AS feed_moisture_lab
          FROM mines_cobp_sample_analysis
         WHERE Sampling_Type = 'Feed'
           AND Prod_date BETWEEN :from_date AND :to_date
         GROUP BY Prod_date
         ORDER BY Prod_date
    """)
    rows = db.execute(sql, {"from_date": from_date, "to_date": to_date}).fetchall()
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
    tailings_q = _get_tailings_cr(db, from_date, to_date)
    lab_moist  = _get_lab_feed_moisture(db, from_date, to_date)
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
