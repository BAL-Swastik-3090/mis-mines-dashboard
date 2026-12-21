"""Six Sigma Analysis — every portal data point the page links to, in one place.

READ-ONLY. Each function reads tables the portal already keeps and that other
screens or modules fill in. Nothing here writes, and nothing here supplies a
figure of its own: where the portal holds no value, the function returns None
and the page says so ("not set in the portal") rather than inventing one.

Sources, by what they feed:

  KPI plan vs actual (beyond ore / OB / COB / despatch, which come through the
  production and despatch services):
    dewatering        minehub.dewatering_daily_data  plan_disposal_m3 / actual_disposal_m3
    de-silting        minehub.desilting_plan (plan) + production.get_desilt_actual (SAP actual)
    LG / tailing shifting, rehandling
                      minehub.shifting_plan / minehub.shifting_actual, by material
  Targets and limits
    TPM, safety, HR   sop_kpi_master (Target, Upper_Limit, Lower_Limit, KAM) for the
                      mines plant, with the latest sop_kpi_actual
    mines KPI targets mines_kpi_master.TargetValue (used as soon as it is filled in)
    grade plan        tonnage from minehub.excavation_plan (day-wise, summed over the
                      months the window spans); Cr2O3_Percentage / CrFe_Ratio still
                      from mines_monthly_excavation_plan until minehub.grade_spec is filled
    COB feed / concentrate grade plan
                      mines_cobp_plan via production.get_daily_cob_plan
  Owners and actions
    loss-head owner, function, action
                      minehub.lcm_loss_head_setting (effective-dated)
    accountable roles minehub.lcm_role_master + minehub.lcm_role_setting (effective-dated)
  SIPOC
    vendors           mines_agency_master
    fleet             minehub.oee_equip_master (class x category)
    operators         minehub.operator
    process steps     minehub.face_activity
    customers         quality_e2e destinations + minehub.plant
  Environment and safety
    rainfall          minehub.dewatering_daily_data.rainfall_mm
    safety            safety_observations for the mines plant
  Tipper fleet
    engine / breakdown / availability / utilisation
                      equipment.get_tipper_summary (telematics + SAP PM)
    trips             equipment.get_dumper_trips (IMOS shift log)
    fleet (make)      minehub.oee_equip_master tipper names
"""
from __future__ import annotations

import re
import logging
from collections import Counter, defaultdict
from datetime import date
from typing import Any

import numpy as np
from scipy import stats
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import minehub_db
from app.services import equipment as equipment_svc
from app.services import production as prod_svc


logger = logging.getLogger(__name__)


def _f(v: Any) -> float | None:
    try:
        return float(v) if v is not None and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _r(v: float | None, dp: int = 2) -> float | None:
    if v is None or (isinstance(v, float) and (np.isnan(v) or np.isinf(v))):
        return None
    return round(float(v), dp)


def _pg_rows(sql: str, params: dict | None = None) -> list[dict]:
    """Rows from the MineHub platform database, or [] when it is not configured
    or not reachable — a missing source empties its panel, never the page."""
    if minehub_db.SessionLocal is None:
        return []
    with minehub_db.SessionLocal() as pg:
        return [dict(r._mapping) for r in pg.execute(text(sql), params or {})]


def _pg_has(schema: str, table: str) -> bool:
    """Whether the platform database holds this table (some SAP-side tables
    are mirrored into PostgreSQL schema `balcorpdb`, some not yet)."""
    return bool(_pg_rows("""SELECT 1 FROM information_schema.tables
                            WHERE table_schema = :s AND table_name = :t""", {"s": schema, "t": table}))


# MySQL (balcorpdb) is read ONLY for planning data; everything else comes from
# PostgreSQL. A source with no PostgreSQL copy yet reads as empty ("not set in
# the portal") and is picked up with no code change once it is mirrored.
def _my_rows(db: Session, sql: str, params: dict | None = None) -> list[dict]:
    return [dict(r._mapping) for r in db.execute(text(sql), params or {})]


# ── The mines plant ──────────────────────────────────────────────────────────
def mines_plant() -> dict | None:
    """The mines' own plant code and name, from the platform's plant register."""
    rows = _pg_rows("SELECT code, name FROM minehub.plant WHERE name ILIKE '%mine%' ORDER BY code LIMIT 1")
    return rows[0] if rows else None


# ── KPI plan vs actual held in the platform database ─────────────────────────
def platform_kpis(db: Session, fd: date, td: date) -> list[dict]:
    """Dewatering, de-silting and the shifting materials: plan and actual.

    Each comes back as {key, label, uom, plan, actual}; a KPI with no plan in
    the period is left out rather than shown at 0%.
    """
    p = {"f": fd, "t": td}
    out: list[dict] = []

    dw = _pg_rows("""SELECT SUM(plan_disposal_m3) plan, SUM(actual_disposal_m3) actual
                     FROM minehub.dewatering_daily_data WHERE data_date BETWEEN :f AND :t""", p)
    if dw and _f(dw[0]["plan"]):
        out.append({"key": "dewatering", "label": "Dewatering", "uom": "m³",
                    "plan": _f(dw[0]["plan"]), "actual": _f(dw[0]["actual"]) or 0.0,
                    "source": "minehub.dewatering_daily_data"})

    ds = _pg_rows("SELECT SUM(plan_qty) plan FROM minehub.desilting_plan WHERE plan_date BETWEEN :f AND :t", p)
    if ds and _f(ds[0]["plan"]):
        out.append({"key": "desilting", "label": "De-silting", "uom": "CuM",
                    "plan": _f(ds[0]["plan"]), "actual": _f(prod_svc.get_desilt_actual(db, fd, td)) or 0.0,
                    "source": "minehub.desilting_plan + SAP day-wise excavation"})

    # Latest revision per day and material, so a re-entered plan is counted once.
    plan = {r["material"]: _f(r["qty"]) for r in _pg_rows("""
        SELECT material, SUM(qty_cum) qty FROM (
          SELECT DISTINCT ON (plan_date, material) plan_date, material, qty_cum
          FROM minehub.shifting_plan WHERE plan_date BETWEEN :f AND :t
          ORDER BY plan_date, material, revision DESC) x GROUP BY material""", p)}
    act = {r["material"]: _f(r["qty"]) for r in _pg_rows("""
        SELECT material, SUM(qty_cum) qty FROM (
          SELECT DISTINCT ON (actual_date, material) actual_date, material, qty_cum
          FROM minehub.shifting_actual WHERE actual_date BETWEEN :f AND :t
          ORDER BY actual_date, material, revision DESC) x GROUP BY material""", p)}
    for mat in sorted(plan):
        if not plan[mat]:
            continue
        # Short codes (LG) stay as written; words read as words.
        word = mat if len(mat) <= 3 else mat.replace("_", " ").title()
        label = word if mat.upper().startswith("REHAND") else f"{word.rstrip('s')} shifting"
        out.append({"key": f"shift_{mat.lower()}", "label": label, "uom": "CuM",
                    "plan": plan[mat], "actual": act.get(mat) or 0.0,
                    "source": "minehub.shifting_plan / shifting_actual"})
    return out


# ── Targets and limits ───────────────────────────────────────────────────────
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def _first_num(s: Any) -> float | None:
    m = _NUM.search(str(s or ""))
    return float(m.group()) if m else None


def sop_targets(db: Session, plant_code: str | None, td: date) -> list[dict]:
    """The mines plant's SOP KPIs with target, limits, KAM and latest actual.

    Status is judged only against the stored limits; a KPI whose target is
    a trend ("Increase YoY") has no limit to test and reports "trend".
    """
    if not plant_code:
        return []
    if not (_pg_has("balcorpdb", "sop_kpi_master") and _pg_has("balcorpdb", "sop_kpi_actual")):
        return []
    rows = _pg_rows("""
        SELECT m.area_code AS "Area_Code", m.kpi_code AS "Kpi_Code", m.pillar_name AS "Pillar_Name",
               m.kpi_name AS "Kpi_Name", m.kpi_defination AS "Kpi_Defination", m.target AS "Target",
               m.upper_limit AS "Upper_Limit", m.lower_limit AS "Lower_Limit", m.kam AS "KAM",
               a.actual_value AS "Actual_Value", a.kpi_date AS "Kpi_Date", a.remarks AS "Remarks"
        FROM balcorpdb.sop_kpi_master m
        LEFT JOIN balcorpdb.sop_kpi_actual a
          ON a.plant_code = m.plant_code AND a.area_code = m.area_code AND a.kpi_code = m.kpi_code
         AND a.kpi_date = (SELECT MAX(x.kpi_date) FROM balcorpdb.sop_kpi_actual x
                            WHERE x.plant_code = m.plant_code AND x.area_code = m.area_code
                              AND x.kpi_code = m.kpi_code AND x.kpi_date <= :td)
        WHERE m.plant_code = :p
        ORDER BY m.area_code, m.kpi_code""", {"p": plant_code, "td": td})
    names: dict[str, str] = {}   # the employee name lookup lives in MySQL; the KAM code is shown
    out = []
    for r in rows:
        up, lo, val = _f(r["Upper_Limit"]), _f(r["Lower_Limit"]), _first_num(r["Actual_Value"])
        if val is None:
            status = "no actual"
        elif up is None and lo is None:
            status = "trend"
        elif (up is not None and val > up) or (lo is not None and val < lo):
            status = "off target"
        else:
            status = "on target"
        out.append({
            "pillar": r["Pillar_Name"], "name": r["Kpi_Name"], "definition": r["Kpi_Defination"],
            "target": r["Target"], "upper": up, "lower": lo,
            "actual": r["Actual_Value"], "actual_value": val,
            "as_of": str(r["Kpi_Date"]) if r["Kpi_Date"] else None,
            "kam": names.get(str(r["KAM"]), r["KAM"]), "status": status,
        })
    return out


def _kam_names(db: Session, emp_ids: list) -> dict[str, str]:
    ids = sorted({str(e) for e in emp_ids if e})
    if not ids:
        return {}
    try:
        from app.services.people import names_for
        return {str(k): v for k, v in (names_for(db, ids) or {}).items()}
    except Exception:  # noqa: BLE001 — a name lookup must not fail the page
        return {}


def mines_kpi_targets(db: Session) -> list[dict]:
    """Targets entered in the mines KPI master. Empty until somebody fills
    TargetValue in; the page then picks them up with no code change."""
    return [{"name": (r["KPIName"] or "").strip(), "department": r["Department"], "uom": r["UOM"],
             "frequency": r["Frequency"], "target": _f(r["TargetValue"])}
            for r in (_pg_rows("""SELECT kpiname AS "KPIName", department AS "Department", uom AS "UOM",
                                         frequency AS "Frequency", targetvalue AS "TargetValue"
                                  FROM balcorpdb.mines_kpi_master
                                  WHERE isactive = 1 AND targetvalue IS NOT NULL""")
                      if _pg_has("balcorpdb", "mines_kpi_master") else [])]


def grade_plan(db: Session, fd: date, td: date) -> list[dict]:
    """Planned tonnage, Cr2O3 % and Cr:Fe by grade for the months in the period.

    TONNAGE is the mine's own day-wise Excavation Plan — minehub.excavation_plan,
    the same HG_QTY/MG_QTY/LG_QTY grain lcm._grade_plan already reads — summed
    over the WHOLE MONTHS the window spans. Whole months, not the window's own
    days, because the screen states this target as "monthly plan" and the KPI it
    feeds is read against the month.

    It used to be summed from mines_monthly_excavation_plan on balcorpdb. The
    two agree exactly where both are filled (July, October and November 2026 all
    reconcile to the tonne), and the day-wise plan is the one still being filed:
    the monthly table has no ORE row after November 2026, so December read as a
    plan of zero. Months before February 2026 will MOVE, and should -- the
    day-wise plan was not yet being kept then, so those months disagree by
    thousands of tonnes and the monthly table is the better record of them.

    QUALITY (Cr2O3 %, Cr:Fe) has no day-wise source and is still read from
    balcorpdb. excavation_plan carries the three grade tonnages and no assay
    columns at all; minehub.grade_spec is shaped for exactly this and is EMPTY.
    So this is the last MySQL read on the page, it is now scoped to the two
    assay columns alone, and it goes the moment grade_spec is filled -- which
    is the mine's numbers to give, not a code change.

    The monthly table's Tonnage is still read, but ONLY as the weight for
    averaging the assay across the sub-lots a grade is planned in. It is never
    the tonnage reported here.
    """
    rows = _pg_rows("""
        SELECT COALESCE(SUM(hg_qty), 0) AS hg,
               COALESCE(SUM(mg_qty), 0) AS mg,
               COALESCE(SUM(lg_qty), 0) AS lg
          FROM minehub.excavation_plan
         WHERE prod_date >= date_trunc('month', CAST(:fd AS date))
           AND prod_date <  date_trunc('month', CAST(:td AS date)) + INTERVAL '1 month'
    """, {"fd": fd, "td": td})
    tons = {"HG": _f(rows[0]["hg"]) or 0.0,
            "MG": _f(rows[0]["mg"]) or 0.0,
            "LG": _f(rows[0]["lg"]) or 0.0} if rows else {"HG": 0.0, "MG": 0.0, "LG": 0.0}

    # Assay only -- balcorpdb, until grade_spec is filled. A range such as
    # "40-52" contributes its lower bound, which is how a grade floor is read.
    acc: dict[str, dict] = defaultdict(lambda: {"cr": 0.0, "crt": 0.0, "fe": 0.0,
                                                "fet": 0.0, "crmin": None})
    try:
        assay = _my_rows(db, """
            SELECT Grade, Tonnage, Cr2O3_Percentage, CrFe_Ratio
              FROM mines_monthly_excavation_plan
             WHERE Mode = 'ORE' AND Prod_Month BETWEEN :fm AND :tm AND Tonnage > 0""",
            {"fm": fd.strftime("%Y-%m"), "tm": td.strftime("%Y-%m")})
    except Exception:                                   # noqa: BLE001
        # The quality half going missing empties two CTQ rows; it must never
        # take the tonnage down with it.
        logger.warning("grade plan: assay unreadable on balcorpdb, "
                       "reporting tonnage only for %s..%s", fd, td, exc_info=True)
        assay = []

    for r in assay:
        g = (r["Grade"] or "").strip().upper()
        w = _f(r["Tonnage"]) or 0.0            # weight for the average, not the plan
        cr, fe = _first_num(r["Cr2O3_Percentage"]), _first_num(r["CrFe_Ratio"])
        a = acc[g]
        if cr:
            a["cr"] += cr * w; a["crt"] += w
            a["crmin"] = cr if a["crmin"] is None else min(a["crmin"], cr)
        if fe:
            a["fe"] += fe * w; a["fet"] += w

    out = []
    for g in sorted(set(tons) | set(acc)):
        t, a = tons.get(g, 0.0), acc.get(g)
        if not t and not a:
            continue
        out.append({
            "grade": g,
            "tonnage": _r(t, 0),
            "cr2o3_plan": _r(a["cr"] / a["crt"], 2) if a and a["crt"] else None,
            "cr2o3_min": a["crmin"] if a else None,
            "crfe_plan": _r(a["fe"] / a["fet"], 2) if a and a["fet"] else None,
        })
    return out


def cob_grade_plan(db: Session, fd: date, td: date) -> dict | None:
    rows = prod_svc.get_daily_cob_plan(db, fd, td)
    q = sum(_f(r["feed_plan"]) or 0 for r in rows)
    if not q:
        return None
    feed = sum((_f(r["feed_plan"]) or 0) * (_f(r["feed_cr2o3_plan"]) or 0) for r in rows) / q
    cq = sum(_f(r["cob_plan"]) or 0 for r in rows)
    conc = (sum((_f(r["cob_plan"]) or 0) * (_f(r["conc_cr2o3_plan"]) or 0) for r in rows) / cq) if cq else None
    return {"feed_qty_plan": _r(q, 1), "feed_cr2o3_plan": _r(feed, 2), "conc_cr2o3_plan": _r(conc, 2)}


# ── Owners and actions ───────────────────────────────────────────────────────
def loss_head_settings(td: date) -> dict[str, dict]:
    """Per loss-head column: the owner, owning function and standing action in
    force on the last day of the period (minehub.lcm_loss_head_setting)."""
    # Owner and type from the latest revision; function and action from the
    # latest revision that states one — a re-assignment that only changes the
    # owner leaves those blank and should not erase the standing action.
    rows = _pg_rows("""
        SELECT column_name, label, loss_type, kam_name, role_code, owning_function, action_text, effective_from
        FROM minehub.lcm_loss_head_setting
        WHERE is_active AND effective_from <= :td
        ORDER BY column_name, effective_from DESC, revision DESC""", {"td": td})
    out: dict[str, dict] = {}
    for r in rows:
        cur = out.setdefault(r["column_name"], {
            "label": r["label"], "loss_type": r["loss_type"], "kam": r["kam_name"], "role_code": r["role_code"],
            "function": None, "action": None, "effective_from": str(r["effective_from"])})
        if cur["function"] is None and (r["owning_function"] or "").strip():
            cur["function"] = r["owning_function"]
        if cur["action"] is None and (r["action_text"] or "").strip():
            cur["action"] = r["action_text"]
    return out


def accountable_roles(on: date) -> list[dict]:
    """The LCM accountability tree as the LCM page shows it on the date: the
    platform's own owner rule (an explicit setting, else the KAM holding most
    of the node's loss heads), via services/lcm_settings.py."""
    from app.services import lcm_settings as lset
    settings = lset.resolve_detached(on) or {}
    return [{"code": r["role_code"], "title": r["title"], "owner": r.get("owner_kam"),
             "parent": r.get("parent_role_code"), "order": r.get("sl_order")}
            for r in sorted(settings.get("roles") or [], key=lambda r: r.get("sl_order") or 99)
            if r["role_code"] != "UNMAPPED"]


# ── SIPOC ────────────────────────────────────────────────────────────────────
def sipoc(db: Session, destinations: list[str], outputs: list[dict]) -> dict:
    # Counted, not named: the page does not publish agency / vendor names.
    agencies = _pg_rows("SELECT COUNT(*) n FROM minehub.agency_master WHERE status = 'A'")
    n_ag = agencies[0]["n"] if agencies else 0
    fleet = [{"cls": r["equipment_class"].title(), "category": r["category"].title(), "n": r["n"]}
             for r in _pg_rows("""SELECT equipment_class, category, COUNT(*) n FROM minehub.oee_equip_master
                                  GROUP BY 1, 2 ORDER BY 1, 2""")]
    ops = _pg_rows("SELECT COUNT(*) n FROM minehub.operator")
    steps = [r["label"] for r in _pg_rows(
        "SELECT label FROM minehub.face_activity WHERE is_active ORDER BY sort_order")]
    cob = [r["name"] for r in _pg_rows("SELECT name FROM minehub.plant WHERE name ILIKE '%cob%'")]
    return {
        "suppliers": [f"{n_ag} active agenc{'y' if n_ag == 1 else 'ies'} registered"] if n_ag else [],
        "inputs": [f"{f['n']} {f['category'].lower()} {f['cls'].lower()}{'s' if f['n'] != 1 else ''}" for f in fleet]
                  + ([f"{ops[0]['n']} registered operators"] if ops and ops[0]["n"] else []),
        "process": steps,
        "outputs": [f"{o['label']} ({o['uom']})" for o in outputs],
        "customers": sorted(set(destinations)) + cob,
    }


# ── Environment and safety ───────────────────────────────────────────────────
def daily_rainfall(fd: date, td: date) -> dict[str, float]:
    return {str(r["d"]): _f(r["mm"]) or 0.0 for r in _pg_rows("""
        SELECT data_date d, MAX(rainfall_mm) mm FROM minehub.dewatering_daily_data
        WHERE data_date BETWEEN :f AND :t GROUP BY data_date""", {"f": fd, "t": td})}


def safety_observations(db: Session, plant_code: str | None, fd: date, td: date) -> dict | None:
    if not plant_code:
        return None
    rows = _pg_rows("""
        SELECT obs_status AS "OBS_STATUS", priority_level AS "PRIORITY_LEVEL" FROM balcorpdb.safety_observations
        WHERE kpi_func_plant_cd = :p AND observation_date BETWEEN :f AND :t""",
        {"p": plant_code, "f": fd, "t": td})
    st = Counter((r["OBS_STATUS"] or "Unknown").strip() for r in rows)
    pr = Counter((r["PRIORITY_LEVEL"] or "Unknown").strip() for r in rows)
    return {"n": len(rows), "by_status": dict(st.most_common()), "by_priority": dict(pr.most_common())}


# ── Tipper fleet ─────────────────────────────────────────────────────────────
def _key(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (name or "").upper())


def _make(name: str) -> str:
    m = re.match(r"[A-Za-z]+", name or "")
    return m.group().upper() if m else "OTHER"


def tipper_fleet(db: Session, fd: date, td: date) -> dict:
    """Per-tipper telematics, breakdown and trip figures, split by make.

    The make is the leading word of the tipper's name in the equipment master
    (MAN, PRIMA). Telematics and SAP breakdowns are wired for MAN only in the
    portal, so engine hours, availability and utilisation exist for that make;
    trips exist for every make.
    """
    master = [r["equipment_name"] for r in _pg_rows(
        "SELECT equipment_name FROM minehub.oee_equip_master WHERE equipment_class = 'TIPPER'")]
    make_of = {_key(n): _make(n) for n in master}
    # `db` is MySQL (breakdowns), the sensor feed is read on minehub — the
    # signature equipment.get_tipper_summary has carried since the telematics move.
    if minehub_db.SessionLocal is None:
        summ = {}
    else:
        with minehub_db.SessionLocal() as mh:
            summ = equipment_svc.get_tipper_summary(db, mh, fd, td)
    trips = equipment_svc.get_dumper_trips(db, fd, td)

    rows: dict[str, dict] = {}
    for m in summ.get("machines") or []:
        k = _key(m["vehicle_desc"])
        rows[k] = {"name": m.get("sap_name", m["vehicle_desc"]).split(" (")[0], "make": make_of.get(k, _make(m["vehicle_desc"])),
                   "eng_hr": _f(m.get("eng_hr_mtd")), "bd_hr": _f(m.get("bd_hr")), "bd_count": m.get("bd_count"),
                   "avail_pct": _f(m.get("avail_pct")), "util_pct": _f(m.get("util_pct")),
                   "mttr": _f(m.get("mttr")), "mtbf": _f(m.get("mtbf")), "trips": None, "active_days": None}
    for t in trips.get("rows") or []:
        k = _key(t["dumper_name"])
        r = rows.setdefault(k, {"name": t["dumper_name"], "make": make_of.get(k, _make(t["dumper_name"])),
                                "eng_hr": None, "bd_hr": None, "bd_count": None, "avail_pct": None,
                                "util_pct": None, "mttr": None, "mtbf": None})
        r["trips"] = _f(t.get("total_trips"))
        r["active_days"] = t.get("active_days")
    for r in rows.values():
        r["trips_per_day"] = _r(r["trips"] / r["active_days"], 2) if r.get("trips") and r.get("active_days") else None
        r["trips_per_eng_hr"] = _r(r["trips"] / r["eng_hr"], 3) if r.get("trips") and r.get("eng_hr") else None
    machines = sorted(rows.values(), key=lambda r: (r["make"], r["name"]))
    makes = sorted({r["make"] for r in machines})

    # Make vs make on what every make has: trips per active day.
    tests = []
    if len(makes) >= 2:
        a_mk, b_mk = makes[0], makes[1]
        for metric, label in (("trips_per_day", "Trips / active day"), ("trips", "Total trips")):
            a = [r[metric] for r in machines if r["make"] == a_mk and r.get(metric) is not None]
            b = [r[metric] for r in machines if r["make"] == b_mk and r.get(metric) is not None]
            if len(a) >= 3 and len(b) >= 3:
                w = stats.ttest_ind(a, b, equal_var=False)
                tests.append({"metric": label, "a": a_mk, "b": b_mk,
                              "a_mean": _r(np.mean(a)), "a_sd": _r(np.std(a, ddof=1)), "a_n": len(a),
                              "b_mean": _r(np.mean(b)), "b_sd": _r(np.std(b, ddof=1)), "b_n": len(b),
                              "t": _r(float(w.statistic), 3), "p": float(w.pvalue),
                              "mw_p": float(stats.mannwhitneyu(a, b).pvalue),
                              "levene_p": float(stats.levene(a, b).pvalue)})

    # Regression and correlation where telematics exists.
    tele = [r for r in machines if r.get("eng_hr") and r.get("trips") is not None and r.get("util_pct") is not None]
    reg = None
    if len(tele) >= 3:
        x = np.array([r["util_pct"] for r in tele], dtype=float)
        y = np.array([r["trips"] for r in tele], dtype=float)
        if np.std(x) > 0:
            lr = stats.linregress(x, y)
            reg = {"x": "Utilisation %", "y": "Trips", "slope": _r(lr.slope, 4), "intercept": _r(lr.intercept, 3),
                   "r2": _r(lr.rvalue ** 2, 4), "p": float(lr.pvalue), "n": len(tele),
                   "points": [[r["util_pct"], r["trips"], r["name"]] for r in tele]}
    corr = None
    fields = [("eng_hr", "Engine h"), ("bd_hr", "BD h"), ("trips", "Trips"), ("avail_pct", "Avail %"),
              ("util_pct", "Util %"), ("trips_per_eng_hr", "Trips / eng h")]
    full = [r for r in tele if all(r.get(f) is not None for f, _ in fields)]
    if len(full) >= 4:
        M = np.array([[r[f] for f, _ in fields] for r in full], dtype=float)
        keep = [i for i in range(M.shape[1]) if np.std(M[:, i]) > 0]
        if len(keep) >= 2:
            C = np.corrcoef(M[:, keep], rowvar=False)
            corr = {"labels": [fields[i][1] for i in keep], "m": [[_r(v, 2) for v in row] for row in C], "n": len(full)}

    return {"makes": makes, "machines": machines, "tests": tests, "regression": reg, "correlation": corr,
            "fleet": {"mttr": summ.get("fleet_mttr"), "mtbf": summ.get("fleet_mtbf"),
                      "eng_hr": summ.get("total_eng_hr"), "bd_hr": summ.get("total_bd_hr"),
                      "trips": trips.get("total_trips")}}
