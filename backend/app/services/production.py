"""
Production service — all DB query logic for Ore, OB, COB KPIs.
Queries are raw SQL via SQLAlchemy text() for performance & clarity.
"""
from datetime import date, timedelta
from sqlalchemy.orm import Session
from sqlalchemy import text

# Production is net of SAP reversal documents — see sap_movement for the rule and
# the proof against SAP. Summing QUANTITY without this counts a mistaken posting
# AND its correction: Aug 2026 ore read 19,982 MT against SAP's 16,542.
from app.services.sap_source import sap_one, sap_rows, sap_session
from app.services.sap_movement import PRODUCTION_QTY
# The de-silting plan, the one figure on this page that is not in balcorpdb.
from app.services import desilting_plan
from app.services.plan_source import plan_one, plan_rows


# ── Material number constants (pp_production.MATERIAL_NO) ─────
ORE_LG_NO = "000000000025000003"    # LOW GRADE ORE(-40%CR2O3)
ORE_MG_NO = "000000000025000001"    # 40-52% CHROME ORE
ORE_HG_NO = "000000000025000002"    # +52% CHROME ORE
OB_NO     = "000000000016000009"    # OVERBURDEN
# COB matched by MATERIAL_DESC (no MATERIAL_NO change requested)
COB_MATERIAL = "CONCENTRATE WITH STD MOISTURE"
PLANT_MINES  = "1200"
PLANT_COBP   = "1210"


def _f(v) -> float | None:
    """Convert Decimal/None to float safely."""
    return float(v) if v is not None else None


def _date_spine(from_date: date, to_date: date) -> list:
    """All dates from from_date to to_date inclusive."""
    n = (to_date - from_date).days + 1
    return [from_date + timedelta(days=i) for i in range(n)]


def _pct(actual, plan) -> float | None:
    if actual is None or plan is None or plan == 0:
        return None
    return round(float(actual) / float(plan) * 100, 1)


# ── 1. Daily actuals from pp_production ──────────────────────
def get_daily_actuals(db: Session, from_date: date, to_date: date) -> list[dict]:
    """
    Returns one row per POSTING_DATE with:
    ore_lg, ore_mg, ore_hg, ore_total, ob_qty, cob_qty
    """
    sql = text(f"""
        SELECT
            POSTING_DATE                                                          AS dt,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO = :lg       THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS ore_lg,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO = :mg       THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS ore_mg,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO = :hg       THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS ore_hg,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO IN (:lg, :mg, :hg)
                                                  THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS ore_total,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO = :ob       THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS ob_qty,
            SUM(CASE WHEN PLANT = :plant_cobp
                      AND MATERIAL_DESC = :cob    THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS cob_qty
        FROM pp_production
        WHERE POSTING_DATE BETWEEN :from_date AND :to_date
          AND PLANT IN (:plant_mines, :plant_cobp)
        GROUP BY POSTING_DATE
        ORDER BY POSTING_DATE
    """)
    # Read from the SAP OData feed in Postgres, where POSTING_DATE is
    # indexed. Against balcorpdb this one query took 1,978 ms, reading 336,701
    # rows to find the mine's 3,381 — that table carries no index on a date and
    # is not ours to add one to.
    with sap_session(db) as sap:
        rows = sap.execute(sql, {
            "plant_mines": PLANT_MINES,
            "plant_cobp":  PLANT_COBP,
            "lg": ORE_LG_NO, "mg": ORE_MG_NO, "hg": ORE_HG_NO,
            "ob": OB_NO, "cob": COB_MATERIAL,
            "from_date": from_date, "to_date": to_date,
        }).fetchall()
    return [dict(r._mapping) for r in rows]


# ── 2. Daily plan from mines_daily_excavation_plan ───────────
def get_daily_ore_ob_plan(db: Session, from_date: date, to_date: date) -> list[dict]:
    """
    Returns one row per Prod_date with ore_plan, ob_plan, hg_plan, mg_plan, lg_plan.
    NOTE: Plan is stored per Shift × Location — SUM groups to daily total.
    OB_QTY_Cum is VARCHAR so CAST to DECIMAL.
    """
    sql = text("""
        SELECT
            Prod_date                                    AS dt,
            SUM(ORE_QTY)                                            AS ore_plan,
            -- per shift x location x face, not cumulative — sum like ORE_QTY
            COALESCE(SUM(OB_QTY_Cum), 0) AS ob_plan,
            SUM(HG_QTY)                                  AS hg_plan,
            SUM(MG_QTY)                                  AS mg_plan,
            SUM(LG_QTY)                                  AS lg_plan
        FROM minehub.excavation_plan
        WHERE Prod_date BETWEEN :from_date AND :to_date
        GROUP BY Prod_date
        ORDER BY Prod_date
    """)
    rows = plan_rows(sql, {"from_date": from_date, "to_date": to_date})
    return [dict(r._mapping) for r in rows]


# ── 3. Daily COB plan from mines_cobp_plan ───────────────────
def get_daily_cob_plan(db: Session, from_date: date, to_date: date) -> list[dict]:
    sql = text("""
        SELECT
            Plan_date           AS dt,
            Concentrate_qty     AS cob_plan,
            Feed_qty            AS feed_plan,
            Tailings_qty        AS tailings_plan,
            Feed_grade_Cr2O3    AS feed_cr2o3_plan,
            Concentrate_grade_Cr2O3 AS conc_cr2o3_plan
        FROM minehub.cobp_plan
        WHERE Plan_date BETWEEN :from_date AND :to_date
        ORDER BY Plan_date
    """)
    rows = plan_rows(sql, {"from_date": from_date, "to_date": to_date})
    return [dict(r._mapping) for r in rows]


# ── 4. Merged day-wise data (actuals + plans joined on date) ──
def _desilt_sources(from_date: date, to_date: date) -> tuple[dict, dict, dict]:
    """The two de-silting sources and the merge of them, day by day.

    ONE MERGE, TWO CALLERS. The MIS card (get_desilt_filled) and the day-wise
    table (_get_silt_daywise) both need "IMOS, topped up where IMOS is silent".
    They had it written out twice and only one copy was ever fixed, so the MIS
    card read 1,192 CuM for December while the Previous Day table read a dash
    for the same days. Two screens, one month, two answers. Now neither can
    drift from the other, because there is only one rule.

    THE FEED WINS EVERY DAY IT HAS FILED. A typed figure stands in where IMOS
    has said nothing; it never competes with a day the feed holds and is never
    blended into one -- the same rule executive_summary._estimates follows for
    SAP.

    Returns (merged, feed, typed). Values are CuM; a missing day is simply
    absent, which is how the callers tell "nobody has said" from "nothing was
    done".
    """
    feed = {r.d: float(r.q) for r in plan_rows(text("""
        SELECT Prod_date AS d, ROUND(SUM(Qty), 2) AS q
          FROM minehub.day_wise_excavation
         WHERE Variant = '4' AND Prod_date BETWEEN :f AND :t
         GROUP BY Prod_date
    """), {"f": from_date, "t": to_date}) if r.q is not None}

    # The mine's own figure, typed into the MIS variance form. Only rows that
    # carry a quantity: a NULL est_actual is a day nobody has answered for,
    # and reading it as 0.0 would report a day of no de-silting against a
    # plan of 323 CuM.
    typed = {r.d: float(r.q) for r in plan_rows(text("""
        SELECT data_date AS d, est_actual AS q
          FROM minehub.prev_day_actual
         WHERE material = 'SILT' AND data_date BETWEEN :f AND :t
    """), {"f": from_date, "t": to_date}) if r.q is not None}

    merged = dict(typed)
    merged.update(feed)
    return merged, feed, typed


def _get_silt_daywise(db: Session, from_date: date, to_date: date) -> dict:
    """De-silting per day: the IMOS feed topped up by the mine's typed figure.

    WAS THE FEED ALONE, and the feed's last Variant='4' row is 4 November 2026.
    Every day since then came back absent, so the Previous Day table's
    DE-SILTING row showed a dash while the mine had typed the figure in and the
    MIS card was already showing it.
    """
    merged, _, _ = _desilt_sources(from_date, to_date)
    return merged


def get_production_daywise(db: Session, from_date: date, to_date: date) -> list[dict]:
    """
    Outer join actuals + plans + de-silting on date.
    Returns unified rows for charts and the day-wise summary table.
    """
    actuals   = {r["dt"]: r for r in get_daily_actuals(db, from_date, to_date)}
    ore_plan  = {r["dt"]: r for r in get_daily_ore_ob_plan(db, from_date, to_date)}
    cob_plan  = {r["dt"]: r for r in get_daily_cob_plan(db, from_date, to_date)}
    silt_data = _get_silt_daywise(db, from_date, to_date)
    # The de-silting plan lives in minehub on POSTGRES while everything
    # else here is MySQL, so it is fetched as a {date: CuM} map and
    # matched on the spine below rather than joined in SQL. plan_for never
    # raises: an unreachable Postgres reports no plan, which is the blank
    # this column held before the upload existed.
    silt_plan = desilting_plan.plan_for(from_date, to_date)

    all_dates = _date_spine(from_date, to_date)

    rows = []
    for dt in all_dates:
        a  = actuals.get(dt, {})
        op = ore_plan.get(dt, {})
        cp = cob_plan.get(dt, {})
        rows.append({
            "date":        dt,
            "ore_actual":  _f(a.get("ore_total")),
            "ore_plan":    _f(op.get("ore_plan")),
            "ore_hg":      _f(a.get("ore_hg")),
            "ore_mg":      _f(a.get("ore_mg")),
            "ore_lg":      _f(a.get("ore_lg")),
            "ob_actual":   _f(a.get("ob_qty")),
            "ob_plan":     _f(op.get("ob_plan")),
            "cob_actual":  _f(a.get("cob_qty")),
            "cob_plan":    _f(cp.get("cob_plan")),
            "hg_plan":     _f(op.get("hg_plan")),
            "mg_plan":     _f(op.get("mg_plan")),
            "lg_plan":     _f(op.get("lg_plan")),
            "silt_actual": silt_data.get(dt),   # None when no silt on that day
            # None where the mine has uploaded no plan for that day --
            # never 0.0, which would read as a day planned at nothing.
            "silt_plan":   silt_plan.get(dt),
        })
    return rows


# ── 5. MTD totals ─────────────────────────────────────────────
def get_mtd_totals(db: Session, from_date: date, to_date: date) -> dict:
    sql_actual = text(f"""
        SELECT
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO IN (:lg, :mg, :hg)  THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS ore_mtd,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO = :ob               THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS ob_mtd,
            SUM(CASE WHEN PLANT = :plant_cobp
                      AND MATERIAL_DESC = :cob            THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS cob_mtd,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO = :hg               THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS hg_mtd,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO = :mg               THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS mg_mtd,
            SUM(CASE WHEN PLANT = :plant_mines
                      AND MATERIAL_NO = :lg               THEN ({PRODUCTION_QTY}) ELSE CAST(0 AS DECIMAL(13,3)) END) AS lg_mtd
        FROM pp_production
        WHERE POSTING_DATE BETWEEN :from_date AND :to_date
          AND PLANT IN (:plant_mines, :plant_cobp)
    """)
    # The plan reads below stay on MySQL: mines_* is the mine's own data,
    # entered through another application, and is not part of the SAP feed.
    with sap_session(db) as sap:
        ar = sap.execute(sql_actual, {
            "plant_mines": PLANT_MINES, "plant_cobp": PLANT_COBP,
            "lg": ORE_LG_NO, "mg": ORE_MG_NO, "hg": ORE_HG_NO,
            "ob": OB_NO, "cob": COB_MATERIAL,
            "from_date": from_date, "to_date": to_date,
        }).fetchone()

    sql_plan = text("""
        SELECT
            SUM(ORE_QTY)                                            AS ore_plan,
            -- per shift x location x face, not cumulative — sum like ORE_QTY
            COALESCE(SUM(OB_QTY_Cum), 0) AS ob_plan,
            SUM(HG_QTY)                             AS hg_plan,
            SUM(MG_QTY)                             AS mg_plan,
            SUM(LG_QTY)                             AS lg_plan
        FROM minehub.excavation_plan
        WHERE Prod_date BETWEEN :from_date AND :to_date
    """)
    pr = plan_one(sql_plan, {"from_date": from_date, "to_date": to_date})

    sql_cob_plan = text("""
        SELECT SUM(Concentrate_qty) AS cob_plan
        FROM minehub.cobp_plan
        WHERE Plan_date BETWEEN :from_date AND :to_date
    """)
    cr = plan_one(sql_cob_plan, {"from_date": from_date, "to_date": to_date})

    # _f() can return None when SQL SUM returns NULL (empty date range).
    # Use "or 0.0" to ensure every MTD field is always a float.
    return {
        "ore_actual": _f(ar.ore_mtd)  or 0.0,
        "ore_plan":   _f(pr.ore_plan) or 0.0,
        "ob_actual":  _f(ar.ob_mtd)   or 0.0,
        "ob_plan":    _f(pr.ob_plan)  or 0.0,
        "cob_actual": _f(ar.cob_mtd)  or 0.0,
        "cob_plan":   _f(cr.cob_plan) or 0.0,
        "hg_actual":  _f(ar.hg_mtd)   or 0.0,
        "mg_actual":  _f(ar.mg_mtd)   or 0.0,
        "lg_actual":  _f(ar.lg_mtd)   or 0.0,
        # sql_plan already computed these — they were being discarded
        "hg_plan":    _f(pr.hg_plan)  or 0.0,
        "mg_plan":    _f(pr.mg_plan)  or 0.0,
        "lg_plan":    _f(pr.lg_plan)  or 0.0,
    }


# ── 6. Today's single-day actuals ────────────────────────────
def get_today_actuals(db: Session, today: date) -> dict:
    rows = get_daily_actuals(db, today, today)
    if not rows:
        return {"ore_total": 0, "ob_qty": 0, "cob_qty": 0,
                "ore_hg": 0, "ore_mg": 0, "ore_lg": 0}
    return rows[0]


def get_today_plan(db: Session, today: date) -> dict:
    op_rows = get_daily_ore_ob_plan(db, today, today)
    cp_rows = get_daily_cob_plan(db, today, today)
    op = op_rows[0] if op_rows else {}
    cp = cp_rows[0] if cp_rows else {}
    return {
        "ore_plan": _f(op.get("ore_plan")),
        "ob_plan":  _f(op.get("ob_plan")),
        "cob_plan": _f(cp.get("cob_plan")),
    }


# ── 7. Re-handling excavation daywise ────────────────────────
def get_rehandling_daywise(db: Session, from_date: date, to_date: date) -> list[dict]:
    """
    Day-wise total excavation from pp_prod_order_confirmation (MINE_EXV work center).
    Deduplicates on (ORDER_NO, CONFIRM_COUNTER, POSTING_DATE) before summing ACTIVITY_CONF_1.
    Returns a full date-spine — dates with no data get total_m3=None.
    """
    sql = text("""
        SELECT POSTING_DATE AS dt, SUM(ACTIVITY_CONF_1) AS total_m3
        FROM (
            SELECT DISTINCT ORDER_NO, CONFIRM_COUNTER, POSTING_DATE, ACTIVITY_CONF_1
            FROM pp_prod_order_confirmation
            WHERE PLANT      = :plant
              AND WORK_CENTER = :work_center
              AND POSTING_DATE BETWEEN :from_date AND :to_date
        ) dedup
        GROUP BY POSTING_DATE
        ORDER BY POSTING_DATE
    """)
    # ON THE FEED. This read was held on balcorpdb deliberately, for a reason
    # that was true when it was written and is not true now: "46 ms against
    # balcorpdb and 284 ms against Postgres". Re-measured 10 December 2026,
    # best of seven, the same query and window:
    #
    #     9 days     MySQL 110.5 ms    Postgres  57.2 ms
    #     1 month    MySQL 111.6 ms    Postgres  55.9 ms
    #     12 months  MySQL 156.6 ms    Postgres  58.8 ms
    #
    # Postgres is the faster side now and stays flat as the range grows, while
    # balcorpdb degrades. EXPLAIN (ANALYZE) puts the server-side cost at 4.0 ms
    # -- the rest is the round trip -- so the missing POSTING_DATE index that
    # the old note was worried about is worth about 2 ms and is not worth
    # having. The sequential scan is over 13 MB.
    #
    # It also ends a split that nobody intended: get_rehandling_mtd below asked
    # the SAME table the SAME question through plan_one, which resolves it on
    # the minehub session's search_path and so read POSTGRES, while this one
    # read MySQL. They agreed when checked -- Dec 1-9 13,176.33 both ways --
    # but one page was adding up two databases and nothing said so.
    rows = sap_rows(db, sql, {
        "plant":       PLANT_MINES,
        "work_center": "MINE_EXV",
        "from_date":   from_date,
        "to_date":     to_date,
    })
    by_date = {r.dt: float(r.total_m3) for r in rows if r.total_m3 is not None}

    return [
        {"date": dt, "total_m3": by_date.get(dt)}
        for dt in _date_spine(from_date, to_date)
    ]


def get_rehandling_mtd(db: Session, from_date: date, to_date: date) -> float:
    """MTD total excavation re-handling in M3 (deduplicated)."""
    sql = text("""
        SELECT SUM(ACTIVITY_CONF_1) AS total_m3
        FROM (
            SELECT DISTINCT ORDER_NO, CONFIRM_COUNTER, POSTING_DATE, ACTIVITY_CONF_1
            FROM pp_prod_order_confirmation
            WHERE PLANT      = :plant
              AND WORK_CENTER = :work_center
              AND POSTING_DATE BETWEEN :from_date AND :to_date
        ) dedup
    """)
    # sap_one, not plan_one. plan_one is for the PLAN tables in minehub; it
    # reached this SAP table only because the minehub session's search_path
    # happens to carry sap_odata_api, which is an accident this should not
    # depend on. The same query, by the same route as the day-wise figure
    # above, so the two cannot drift onto different databases again.
    row = sap_one(db, sql, {
        "plant":       PLANT_MINES,
        "work_center": "MINE_EXV",
        "from_date":   from_date,
        "to_date":     to_date,
    })
    return float(row.total_m3) if row and row.total_m3 is not None else 0.0


# ── 8. De-silting actuals ─────────────────────────────────────
# Source: minehub.day_wise_excavation WHERE Variant='4' (SILT), which is the
# IMOS feed, plus minehub.prev_day_actual for the days IMOS has not filed.
# Note: Qty is stored as VARCHAR in the feed — SUM casts it.
def get_desilt_actual(db: Session, from_date: date, to_date: date) -> float | None:
    """The IMOS feed alone. Kept for callers that want the fed figure only."""
    sql = text("""
        SELECT ROUND(SUM(Qty), 2) AS silt_qty
        FROM minehub.day_wise_excavation
        WHERE Variant = '4'
          AND Prod_date BETWEEN :from_date AND :to_date
    """)
    row = plan_one(sql, {"from_date": from_date, "to_date": to_date})
    val = float(row.silt_qty) if row and row.silt_qty is not None else None
    return val if val and val > 0 else None


def get_desilt_filled(from_date: date, to_date: date) -> dict:
    """De-silting for the day and the month, IMOS topped up by the mine's entry.

    WHY THIS EXISTS. The IMOS de-silting feed stops without warning -- its last
    Variant='4' row is 4 November 2026 -- while the mine goes on typing the
    day's figure into the MIS variance form, which lands in
    minehub.prev_day_actual under material 'SILT'. Reading only the feed left
    the MIS card showing a dash for all of December against a plan of 2,581
    CuM, while the Executive Summary, which already topped the feed up this
    way, showed the month's real 1,192 CuM. Two screens, one month, two
    answers, and neither said which it was reading.

    ONLY WHERE IMOS IS SILENT, exactly as executive_summary._estimates does for
    SAP: a day the feed has answered for is never second-guessed by a typed
    figure. The estimate stands in; it does not compete and it is never blended
    into a day the feed already holds.

    Returns {"td", "mtd", "entry_days", "source"} -- `source` being IMOS, Entry
    or IMOS+Entry, so the card can say where its number came from instead of
    claiming IMOS for a figure a person typed. None, not 0.0, when neither
    source has anything: a dash means "nobody has said", and 0 would mean "no
    de-silting was done", which is a different statement.
    """
    # The same merge the day-wise table reads, not a second copy of it --
    # see _desilt_sources. The two were written out separately and drifted.
    merged, feed, typed = _desilt_sources(from_date, to_date)
    entry_days = len([d for d in typed if d not in feed])

    mtd = round(sum(merged.values()), 2) if merged else None
    td = merged.get(to_date)
    from_feed = any(d in feed for d in merged)
    from_typed = entry_days > 0
    source = ("IMOS+Entry" if from_feed and from_typed
              else "IMOS" if from_feed
              else "Entry" if from_typed else "IMOS")
    return {"td": td if td else None,
            "mtd": mtd if mtd else None,
            "entry_days": entry_days,
            "source": source}
