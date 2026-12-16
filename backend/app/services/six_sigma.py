"""Six Sigma (DMAIC) analysis — the statistics behind the Six Sigma Analysis page.

READ-ONLY. Nothing here queries a table of its own: every input comes from a
service another screen already shows, so a figure on this page can never
disagree with the same figure on the MIS, OEE/LCM or Intelligence pages.

    production / despatch   plan vs actual  -> attainment, DPMO, process sigma
    lcm                     loss heads, Rs, controllable split, KAM tree
    oee                     excavator availability x performance x quality
    quality_e2e             mines vs plant assay pairs -> Bland-Altman MSA
    plant_output            daily ferrochrome Cr %   -> I-MR, capability
    whywhy                  the breakdown register   -> Pareto, chi-square,
                            distribution, Weibull, Kruskal-Wallis, FMEA,
                            c-chart, u-chart

THE SIGMA IS A PLAN-ATTAINMENT SIGMA. Attainment is treated as process yield
and converted with the conventional 1.5 sigma long-term shift:
sigma = PHI^-1(attainment) + 1.5. It is a management indicator, not a
defect-based manufacturing sigma, and the page says so.

NOTHING HERE IS A HARDCODED BUSINESS FIGURE. Targets, limits, owners, actions,
vendor and fleet lists all come from portal tables (see six_sigma_sources.py).
Attainment is judged against the plan itself — the plan is the portal's target.
What remains in code are the statistical method's own definitions (the 1.5
sigma shift, control-chart constants d2/E2/D4, the FMEA scoring scales, the
minimum group size for a test), which no database row could hold.

THE BREAKDOWN REGISTER HAS ITS OWN RANGE. It is filled in after the fact, so
it can end before the period being looked at. The same rule as the
Intelligence page applies: the overlap is analysed and the response says so;
with no overlap the breakdown panels are empty and name the register's range,
rather than quietly showing another period.
"""
from __future__ import annotations

import math
import re
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from typing import Any

import numpy as np
from scipy import stats
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.services import despatch as despatch_svc
from app.services import lcm as lcm_svc
from app.services import oee as oee_svc
from app.services import plant_output as plant_svc
from app.services import production as prod_svc
from app.services import quality_e2e as quality_svc
from app.services import ore_grade as ore_grade_svc
from app.services import cob as cob_svc
from app.services import whywhy as ww
from app.services import six_sigma_sources as src

# ── Method definitions (statistics, not business figures) ───────────────────
SIGMA_SHIFT = 1.5          # conventional long-term to short-term shift
SIGMA_CAP = 6.0            # attainment at or above plan reads as >= 6 sigma
PLAN_PCT = 100.0           # attainment is measured against the plan: plan = 100%
MIN_UCHART_HOURS = 24.0    # a machine needs a day of running to have a rate
MIN_CAUSE_EVENTS = 5       # smallest root-cause group a chi-square / K-W test uses

D2 = 1.128                 # I-MR constants, subgroup n = 2
E2 = 2.66
D4 = 3.267

# FMEA detectability by the recorded root-cause category (1 = always caught,
# 10 = never). The categories are the register's own RCA vocabulary; a cause
# not listed scores the scale's midpoint.
DETECT = {"Operator Error": 7, "Deterioration": 6,
          "Poor Operating Condition": 5, "Poor Basic Condition": 4}
DETECT_DEFAULT = 6

# FMEA severity from the mean repair hours of a failure mode, and occurrence
# from its events per month: (upper bound, score), first band that fits.
SEVERITY_BANDS = [(2, 3), (10, 5), (30, 7), (math.inf, 9)]          # hours
OCCURRENCE_BANDS = [(20, 9), (10, 7), (5, 5), (3, 3), (0, 2)]       # events / month, at least
DAYS_PER_MONTH = 30.44

# Repair-duration histogram edges in hours; the last edge stretches to the
# longest event, so nothing falls outside.
HIST_EDGES = [0, 1, 2, 5, 10, 25, 50, 100, 300]
LONG_REPAIR_HRS = 50        # "long repair" threshold quoted in the histogram note
MIN_PLANT_DAYS = 3          # a plant needs this many Cr % days to be charted


def _band(value: float, bands, at_least: bool = False) -> int:
    for edge, score in bands:
        if (value >= edge) if at_least else (value < edge):
            return score
    return bands[-1][1]

_CACHE: dict[tuple, tuple[float, dict]] = {}
_CACHE_SECONDS = 300


# ── small helpers ────────────────────────────────────────────────────────────
def _f(v: Any) -> float:
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _r(v: float | None, dp: int = 2) -> float | None:
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return round(float(v), dp)


def process_sigma(attainment: float) -> tuple[float, bool]:
    """sigma from a yield in 0..1. Returns (sigma, capped)."""
    if attainment >= 0.999997:
        return SIGMA_CAP, True
    return float(stats.norm.ppf(max(attainment, 1e-6)) + SIGMA_SHIFT), False


def control_rules(x: list[float], cl: float, ucl: float, lcl: float) -> list[dict]:
    """Western Electric / Nelson rules 1-3, as the reference applies them."""
    out: list[dict] = []
    for i, v in enumerate(x):
        if v > ucl or v < lcl:
            out.append({"i": i, "rule": "Beyond 3 sigma"})
    for i in range(7, len(x)):
        s = x[i - 7:i + 1]
        if all(v > cl for v in s) or all(v < cl for v in s):
            out.append({"i": i, "rule": "8 in a row on one side"})
    for i in range(5, len(x)):
        s = x[i - 5:i + 1]
        if all(s[j] > s[j - 1] for j in range(1, 6)) or all(s[j] < s[j - 1] for j in range(1, 6)):
            out.append({"i": i, "rule": "6-point trend"})
    return out


def _five(v: np.ndarray) -> list[float]:
    return [_r(float(np.min(v))), _r(float(np.percentile(v, 25))), _r(float(np.median(v))),
            _r(float(np.percentile(v, 75))), _r(float(np.max(v)))]


# ── Define / Measure: attainment, sigma, COPQ ────────────────────────────────
def _kpi(key: str, label: str, uom: str, plan: float, actual: float) -> dict:
    att = actual / plan if plan else None
    if att is None:
        return {"key": key, "label": label, "uom": uom, "plan": _r(plan, 1),
                "actual": _r(actual, 1), "attainment": None, "dpmo": None,
                "sigma": None, "capped": False}
    sg, capped = process_sigma(att)
    return {"key": key, "label": label, "uom": uom, "plan": _r(plan, 1),
            "actual": _r(actual, 1), "attainment": _r(att * 100, 2),
            "dpmo": _r(max(0.0, 1 - att) * 1e6, 0), "sigma": _r(sg, 2), "capped": capped}


def _kpis(db: Session, fd: date, td: date) -> list[dict]:
    m = prod_svc.get_mtd_totals(db, fd, td)
    dp = despatch_svc.get_plan_summary(db, fd, td)
    da = despatch_svc.get_actuals_summary(db, fd, td)
    out = [
        _kpi("ore", "Ore production", "MT", _f(m["ore_plan"]), _f(m["ore_actual"])),
        _kpi("mg", "MG ore", "MT", _f(m["mg_plan"]), _f(m["mg_actual"])),
        _kpi("lg", "LG ore", "MT", _f(m["lg_plan"]), _f(m["lg_actual"])),
        _kpi("ob", "Overburden", "CuM", _f(m["ob_plan"]), _f(m["ob_actual"])),
        _kpi("cob", "COB concentrate", "MT", _f(m["cob_plan"]), _f(m["cob_actual"])),
        _kpi("despatch", "Total despatch", "MT", _f(dp["mtd_total_plan"]), _f(da["total_actual"])),
    ]
    if _f(m.get("hg_plan")):
        out.insert(1, _kpi("hg", "HG ore", "MT", _f(m["hg_plan"]), _f(m["hg_actual"])))
    # Dewatering, de-silting and the shifting materials, from the platform DB.
    for k in src.platform_kpis(db, fd, td):
        out.append(_kpi(k["key"], k["label"], k["uom"], k["plan"], k["actual"]))
    return [k for k in out if k["plan"]]


def _daily(db: Session, fd: date, td: date) -> list[dict]:
    out = []
    for d in prod_svc.get_production_daywise(db, fd, td):
        p, a = _f(d.get("ore_plan")), d.get("ore_actual")
        if not p or a is None:
            continue
        out.append({"date": str(d["date"]), "plan": _r(p, 1), "actual": _r(_f(a), 1),
                    "attainment": _r(_f(a) / p * 100, 1)})
    return out


# ── SMART goal ───────────────────────────────────────────────────────────────
# Method conventions for the proposed goal, reported in `config` so the page's
# calculation reference shows exactly what was used. The figures they act on
# (baseline, best month, controllable loss) all come from the portal.
GOAL_HISTORY_MONTHS = 12     # look-back for the best demonstrated month
GOAL_MONTH_COVERAGE = 0.8    # a month counts only if >= 80% of its days carry plan + actual
GOAL_GAP_CLOSE = 0.5         # at minimum, close half the gap to plan
GOAL_LOSS_CUT = 0.5          # cut controllable loss by half
GOAL_MONTHS_AHEAD = 4        # deadline: end of the 4th month after the period
GOAL_SUSTAIN_MONTHS = 3      # sustained for this many consecutive months


def _month_end(y: int, m: int) -> date:
    return (date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1))


def _monthly_history(db: Session, td: date) -> list[dict]:
    """Ore attainment of each complete calendar month in the look-back."""
    last = td if td == _month_end(td.year, td.month) else date(td.year, td.month, 1) - timedelta(days=1)
    k = last.year * 12 + last.month - 1 - (GOAL_HISTORY_MONTHS - 1)
    start = date(k // 12, k % 12 + 1, 1)
    agg: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0])
    for r in prod_svc.get_production_daywise(db, start, last):
        p, a = _f(r.get("ore_plan")), r.get("ore_actual")
        if p and a is not None:
            m = str(r["date"])[:7]
            agg[m][0] += p
            agg[m][1] += _f(a)
            agg[m][2] += 1
    out = []
    for m in sorted(agg):
        p, a, n = agg[m]
        y, mo = int(m[:4]), int(m[5:])
        days = _month_end(y, mo).day
        out.append({"month": m, "plan": _r(p, 0), "actual": _r(a, 0), "days": n, "month_days": days,
                    "attainment": _r(a / p * 100, 1), "complete": n >= GOAL_MONTH_COVERAGE * days})
    return out


def _goal(fd: date, td: date, kpis: list[dict], copq: dict | None, history: list[dict]) -> dict | None:
    """Proposed SMART goal: target = the higher of the best demonstrated month
    and closing half of today's gap to plan; controllable loss halved."""
    ore = next((k for k in kpis if k["key"] == "ore"), None)
    if not ore or ore.get("attainment") is None:
        return None
    base = ore["attainment"]
    full = [h for h in history if h["complete"]]
    best = max(full, key=lambda h: h["attainment"]) if full else None
    gap_target = base + GOAL_GAP_CLOSE * max(PLAN_PCT - base, 0)
    target = max(gap_target, best["attainment"] if best else 0)
    target = min(math.ceil(target), PLAN_PCT)
    sg, capped = process_sigma(target / 100)
    k = td.year * 12 + td.month - 1 + GOAL_MONTHS_AHEAD
    deadline = _month_end(k // 12, k % 12 + 1)
    below = [h for h in full if h["attainment"] < PLAN_PCT]
    loss = None
    if copq and copq.get("attributed") is not False and _f(copq.get("controllable_lakh")):
        now = copq["controllable_lakh"]
        loss = {"from_lakh": _r(now, 2), "to_lakh": _r(now * (1 - GOAL_LOSS_CUT), 2),
                "days": (td - fd).days + 1}
    return {
        "baseline_pct": _r(base, 1),
        "target_pct": target,
        "target_sigma": _r(sg, 2), "target_capped": capped,
        "basis": "best_month" if best and best["attainment"] >= gap_target else "gap_close",
        "best_month": best,
        "gap_close_pct": _r(gap_target, 1),
        "loss": loss,
        "deadline": str(deadline),
        "sustain_months": GOAL_SUSTAIN_MONTHS,
        "months_considered": len(full),
        "months_below_plan": len(below),
        "median_month_pct": _r(float(np.median([h["attainment"] for h in full])), 1) if full else None,
        "history": history,
    }


def _copq(db: Session, fd: date, td: date) -> tuple[dict, list[dict], dict]:
    """COPQ exactly as the LCM page values it: the per-equipment Lost Cost
    Matrix (ore) plus LCM for COB (concentrate), grouped onto the KAM Wise Loss
    Tree's nodes the way lcm.get_loss_structure groups them."""
    from app.services.lcm_cob import get_cob_lcm
    from app.services import lcm_settings as lset

    L = lcm_svc.get_lcm_by_equipment(db, fd, td)
    C = get_cob_lcm(db, fd, td)
    totals = L.get("totals") or {}
    basis = L.get("basis") or {}
    costing = L.get("costing") or {}
    cov = L.get("coverage") or {}
    rows = L.get("rows") or []
    cob = _f((C.get("totals") or {}).get("loss_amount"))

    # The tree's nodes and owners, on the same date the LCM page reads them.
    settings = lset.resolve_detached(fd) or {}
    roles = {r["role_code"]: r for r in settings.get("roles") or []}
    root_code, cob_code, unmapped = "CHIEF", lcm_svc.ROLE_COB, lcm_svc.ROLE_UNMAPPED
    split: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        code = r.get("role") or unmapped
        if code not in roles or code == root_code:
            code = unmapped              # shown, never dropped — as the LCM page does
        amt = _f(r.get("loss_amount"))
        if r.get("loss_type") == "Controllable":
            split[code][0] += amt
        else:
            split[code][1] += amt

    kam = []
    for code, meta in sorted(roles.items(), key=lambda kv: kv[1].get("sl_order") or 999):
        if code in (root_code, unmapped):
            continue
        # COB carries one figure: LCM for COB has no controllability axis. It is
        # counted as controllable here, as the project charter treats plant loss.
        ctrl, non = (cob, 0.0) if code == cob_code else split.get(code, [0.0, 0.0])
        kam.append({"name": (meta.get("title") or code).replace("Head ", ""), "owner": meta.get("owner_kam"),
                    "controllable": _r(ctrl / 1e5, 2), "non_controllable": _r(non / 1e5, 2)})
    if unmapped in split:
        c, n = split[unmapped]
        kam.append({"name": "Unmapped loss heads", "owner": None,
                    "controllable": _r(c / 1e5, 2), "non_controllable": _r(n / 1e5, 2)})

    ore_loss = _f(totals.get("loss_amount"))
    ctrl = _f(totals.get("controllable_loss_amount")) + cob
    copq = {
        "total_lakh": _r((ore_loss + cob) / 1e5, 2),
        "ore_loss_lakh": _r(ore_loss / 1e5, 2),
        "cob_loss_lakh": _r(cob / 1e5, 2),
        "controllable_lakh": _r(ctrl / 1e5, 2),
        "controllable_pct": _r(ctrl / (ore_loss + cob) * 100, 1) if (ore_loss + cob) else None,
        "ore_lost_mt": _r(_f(basis.get("ore_deviation")), 0),
        # The LCM's own plan and actual. Its actual adds an estimate for days SAP
        # has not posted yet, so on an open period it can exceed the SAP-only
        # actual the attainment KPI uses; the page states both.
        "lcm_ore_plan": _r(_f(basis.get("ore_plan")), 1),
        "lcm_ore_actual": _r(_f(basis.get("ore_actual")), 1),
        "ore_sap": _r(_f(basis.get("ore_sap")), 1),
        "ore_estimated": _r(_f(basis.get("ore_estimated")), 1),
        "ore_est_days": basis.get("ore_est_days"),
        "ore_factor": _r(_f(basis.get("ore_factor")), 4),
        "ore_loss_hours": _r(_f(basis.get("total_ore_loss_hours")), 1),
        "loss_heads": sum(1 for r in rows if _f(r.get("loss_amount")) > 0),
        "rate": _r(_f(costing.get("weighted_rate")), 0),
        "rate_source": costing.get("source"),
        "shift_log_days": cov.get("ore_days_present"),
        "days": cov.get("days_in_period"),
        "kam": kam,
        # Whether the LCM could attribute the ore loss to heads at all. It needs
        # the equipment excavation plan of the month the period STARTS in (to
        # know which machines dug ore) and shift-log hours for those machines.
        # Without either, every head is zero — a gap in the portal's entries,
        # not a period with no loss — and the page must say so.
        "plan": {"status": (L.get("plan") or {}).get("status"),
                 "month": (L.get("plan") or {}).get("month"),
                 "spans_months": (L.get("plan") or {}).get("spans_months"),
                 "carried_from": (L.get("plan") or {}).get("carried_from")},
        "attributed": bool(cov.get("ore_rows")) and ore_loss > 0,
    }

    # Owner, function and standing action come with each matrix row. Where a
    # newer revision left the function or action blank, the last one the LCM
    # settings stated still stands.
    stated = src.loss_head_settings(td)

    def keep(r, field, fallback):
        v = (r.get(field) or "").strip()
        return v or (stated.get(r.get("column")) or {}).get(fallback)

    heads = sorted(
        ({"label": r["loss_description"], "column": r.get("column"),
          "controllable": r.get("loss_type") == "Controllable",
          "lakh": _r(_f(r["loss_amount"]) / 1e5, 2), "ore_mt": _r(_f(r.get("planned_ore_loss")), 1),
          "ore_hours": _r(_f(r.get("ore_hours")), 1),
          "owner": r.get("kam") or (stated.get(r.get("column")) or {}).get("kam"),
          # The KAM-tree node the head reports to (Six Sigma portfolio: 1st / 2nd line KAM).
          "role": r.get("role"),
          "function": keep(r, "owning_function", "function"),
          "action": keep(r, "action_text", "action")}
         for r in rows if _f(r.get("loss_amount")) > 0),
        key=lambda h: -h["lakh"])

    sim = {"plan": _r(_f(basis.get("ore_plan")), 1), "actual": _r(_f(basis.get("ore_actual")), 1),
           "rate": copq["rate"], "target_pct": PLAN_PCT,
           "heads": [{"label": h["label"], "mt": h["ore_mt"]}
                     for h in sorted(heads, key=lambda h: -h["ore_mt"])
                     if h["controllable"] and h["ore_mt"] > 0]}
    return copq, heads, sim


def _oee(db: Session, fd: date, td: date) -> dict:
    o = oee_svc.get_oee_per_machine(db, fd, td)
    fl = o.get("fleet") or {}
    return {
        "fleet": {**{k: _r(_f(fl.get(k)), 2) for k in ("availability", "performance", "quality", "oee", "deviation_pct")},
                  # Breakdown time % = breakdown hours / calendar hours, the
                  # definition the TPM "Breakdown Time %" KPI is judged on.
                  "bd_time_pct": _r(_f(fl.get("bd_hours")) / _f(fl.get("god_hours")) * 100, 2) if _f(fl.get("god_hours")) else None},
        "machines": [{"machine": m["machine"], "hired": bool(m.get("hired")),
                      "availability": _r(_f(m.get("availability")), 2),
                      "performance": _r(_f(m.get("performance")), 2),
                      "oee": _r(_f(m.get("oee")), 2)} for m in o.get("machines") or []],
    }


# ── Measure: measurement-system check, mines vs plant ───────────────────────
def _bland_altman(name: str, pairs: list[tuple[float, float]], dp: int) -> dict:
    n = len(pairs)
    if n < 3:
        return {"name": name, "n": n, "points": []}
    a = np.array([p[0] for p in pairs])
    b = np.array([p[1] for p in pairs])
    d = a - b
    bias, sd = float(d.mean()), float(d.std(ddof=1))
    t = stats.ttest_rel(a, b)
    try:
        wp = float(stats.wilcoxon(a, b).pvalue) if np.any(d != 0) else 1.0
    except ValueError:
        wp = None
    r = float(stats.pearsonr(a, b).statistic) if np.std(a) and np.std(b) else None
    return {
        "name": name, "n": n, "bias": _r(bias, dp + 2), "sd": _r(sd, dp + 2),
        "loa": [_r(bias - 1.96 * sd, dp + 2), _r(bias + 1.96 * sd, dp + 2)],
        "t": _r(float(t.statistic), 3), "p": _r(float(t.pvalue), 6), "wilcoxon_p": _r(wp, 6),
        "r": _r(r, 4),
        "points": [[_r((x + y) / 2, dp + 2), _r(x - y, dp + 2)] for x, y in pairs],
    }


def _msa(db: Session, fd: date, td: date) -> dict:
    q = quality_svc.get_quality_e2e(db, fd, td)
    cr, crfe = [], []
    # Despatched (mines-side) Cr2O3 and Cr:Fe by grade, quantity-weighted —
    # the actuals the grade CTQs are read against.
    gq: dict[str, dict] = defaultdict(lambda: {"q": 0.0, "cr": 0.0, "crq": 0.0, "fe": 0.0, "feq": 0.0})
    for row in q.get("rows") or []:
        m = row.get("mines") or {}
        g, qty = (row.get("grade") or "").upper(), _f(m.get("qty"))
        if g and qty:
            a = gq[g]
            a["q"] += qty
            if m.get("cr2o3") is not None:
                a["cr"] += _f(m["cr2o3"]) * qty; a["crq"] += qty
            if m.get("cr_fe") is not None:
                a["fe"] += _f(m["cr_fe"]) * qty; a["feq"] += qty
    grade_means = {g: {"qty": _r(a["q"], 1), "cr2o3": _r(a["cr"] / a["crq"], 2) if a["crq"] else None,
                       "cr_fe": _r(a["fe"] / a["feq"], 3) if a["feq"] else None} for g, a in gq.items()}
    for row in q.get("rows") or []:
        m, p = row.get("mines") or {}, row.get("plant") or {}
        if m.get("cr2o3") is not None and p.get("cr2o3") is not None:
            cr.append((_f(m["cr2o3"]), _f(p["cr2o3"])))
        if m.get("cr_fe") is not None and p.get("cr_fe") is not None:
            crfe.append((_f(m["cr_fe"]), _f(p["cr_fe"])))
    return {"pairs": [_bland_altman("Cr₂O₃ %", cr, 1), _bland_altman("Cr:Fe ratio", crfe, 2)],
            "grade_means": grade_means,
            "destinations": [d.get("label") for d in q.get("destinations") or [] if d.get("label")]}


# ── Control: daily plant Cr %, I-MR and capability inputs ───────────────────
def _plant_cr(db: Session, fd: date, td: date, plant: str | None = None) -> dict:
    po = plant_svc.get_plant_output(db, fd, td)
    # Which plants report a Cr % at all in the period, from the data itself.
    cr_days: dict[str, set] = defaultdict(set)
    for r in po.get("rows") or []:
        if r.get("cr") is not None and _f(r.get("yield_t")):
            cr_days[str(r.get("plant"))].add(str(r["date"]))
    plants = [{"key": p["key"], "label": p["label"], "days": len(cr_days.get(str(p["key"]), ()))}
              for p in po.get("plants") or []]
    with_cr = [p for p in plants if p["days"] >= MIN_PLANT_DAYS]
    chosen = plant if plant and any(p["key"] == plant for p in plants) else (
        max(with_cr, key=lambda p: p["days"])["key"] if with_cr else None)

    day_w: dict[str, float] = defaultdict(float)
    day_y: dict[str, float] = defaultdict(float)
    for r in po.get("rows") or []:
        if str(r.get("plant")) != str(chosen) or r.get("cr") is None or not _f(r.get("yield_t")):
            continue
        day_w[str(r["date"])] += _f(r["cr"]) * _f(r["yield_t"])
        day_y[str(r["date"])] += _f(r["yield_t"])
    dates = sorted(day_y)
    x = [day_w[d] / day_y[d] for d in dates]
    plant_label = next((p["label"] for p in plants if p["key"] == chosen), None)
    if len(x) < 3:
        return {"plant": plant_label, "plant_key": chosen, "plants": plants,
                "dates": dates, "x": [_r(v) for v in x], "n": len(x)}
    mr = [abs(x[i] - x[i - 1]) for i in range(1, len(x))]
    xbar, mrbar = float(np.mean(x)), float(np.mean(mr))
    ucl, lcl, mrucl = xbar + E2 * mrbar, xbar - E2 * mrbar, D4 * mrbar
    return {
        "plant": plant_label, "plant_key": chosen, "plants": plants, "n": len(x), "dates": dates,
        "x": [_r(v) for v in x], "mr": [_r(v, 3) for v in mr],
        "yield_t": [_r(day_y[d], 1) for d in dates],
        "xbar": _r(xbar, 3), "mrbar": _r(mrbar, 4), "ucl": _r(ucl, 3), "lcl": _r(lcl, 3),
        "mrucl": _r(mrucl, 4),
        "sigma_within": _r(mrbar / D2, 4), "sigma_overall": _r(float(np.std(x, ddof=1)), 4),
        "weighted_avg": _r(sum(day_w.values()) / sum(day_y.values()), 3),
        "shapiro_p": _r(float(stats.shapiro(x).pvalue), 4),
        "signals_i": control_rules(x, xbar, ucl, lcl),
        "signals_mr": control_rules(mr, mrbar, mrucl, 0.0),
    }


# ── Measure / Analyze / Control: the breakdown register ─────────────────────
def _completeness(recs: list[dict], cov: dict) -> list[dict]:
    n = len(recs) or 1

    def pct(pred) -> float:
        return _r(sum(1 for r in recs if pred(r)) / n * 100, 1)

    def has(v) -> bool:
        return v is not None and str(v).strip() != ""

    rows = [
        ("Notification no.", pct(lambda r: has(r.get("notification_no")))),
        ("Defect noted", pct(lambda r: has(r.get("breakdown_description")))),
        ("Root cause", pct(lambda r: has(r.get("rca_category")))),
        ("Duration", pct(lambda r: _f(r.get("breakdown_duration_hr")) > 0)),
        ("Repair cost", pct(lambda r: _f(r.get("total_cost")) > 0)),
        ("Operator named", pct(lambda r: has(r.get("problem_who")))),
        # The register's why1_q holds the first "why" as raised; why1_a is the
        # answer to it. Which column is which was checked against the counts.
        ("Why-Why raised", pct(lambda r: has(r.get("why1q")))),
        ("Why-Why answered", pct(lambda r: has(r.get("why1")))),
    ]
    if cov.get("days"):
        rows.append(("Ore shift-log days", _r(_f(cov.get("shift_log_days")) / _f(cov["days"]) * 100, 1)))
    return [{"field": f, "pct": p} for f, p in sorted(rows, key=lambda x: -x[1])]


# ── Breakdown events: the Why-Why register, then SAP where it has no entries ──
#
# The Why-Why register (MPICC) carries the root-cause analysis of each
# breakdown, but maintenance files it after the event, and it can lag the
# calendar by weeks: on 7 Dec 2026 it ended at 31 Oct, so a November filter
# emptied every breakdown panel although SAP held 75 November breakdowns.
#
# So: for the part of the period the register covers, the register (with its
# RCA); for any part it does not, the SAP maintenance notifications themselves
# (IW29, type M2, the mine's plant and work centre -- the same selection the
# LCM screen uses), with SAP's own RCFA code as the root cause. Each source's
# span is returned, and the page says which panel figures came from where.
#
# Both are read from PostgreSQL (mpicc.*, sap_odata_api.*), not the shared
# MySQL: only planning and tipper data are to be read from MySQL.
_REG_A = "mpicc.mpicc_whywhy_analysis"
_REG_R = "mpicc.mpicc_whywhy_rows"
_SAP_N = "sap_odata_api.zpm_iw29_notifications"


def _reg_extent(pg: Session) -> tuple[date | None, date | None]:
    r = pg.execute(text(f"SELECT MIN(breakdown_date), MAX(breakdown_date) FROM {_REG_A}")).fetchone()
    return (r[0], r[1]) if r else (None, None)


def _reg_records(pg: Session, f: date, t: date) -> list[dict]:
    rows = pg.execute(text(f"""
        SELECT a.id, a.notification_no, a.equipment_desc, a.breakdown_date,
               a.shift, a.breakdown_start_time, a.breakdown_duration_hr,
               a.total_cost, a.breakdown_description, a.immediate_action,
               a.rca_category, a.rca_sub_category, a.problem_who,
               TRIM(COALESCE(w.why1_a, '')) AS why1,
               TRIM(COALESCE(w.why1_q, '')) AS why1q
          FROM {_REG_A} a
          LEFT JOIN {_REG_R} w ON w.whywhy_id = a.id
         WHERE a.breakdown_date BETWEEN :f AND :t"""), {"f": f, "t": t}).fetchall()
    out = [dict(r._mapping) for r in rows]
    for r in out:
        r["_src"] = "register"
    return out


def _hhmmss(v) -> dt_time:
    s = re.sub(r"\D", "", str(v or ""))[:6].ljust(6, "0")
    try:
        return dt_time(int(s[0:2]) % 24, int(s[2:4]) % 60, int(s[4:6]) % 60)
    except ValueError:
        return dt_time(0, 0)


def _covers(s: dict, tm: dt_time) -> bool:
    a, b = s["start_time"], s["end_time"]
    return (a <= tm < b) if not s["crosses_midnight"] else (tm >= a or tm < b)


def _rotating(cal: list[dict]) -> list[dict]:
    """Drop overlay shifts (the office 'General shift'): a shift every quarter-
    hour of which some other shift also covers. What is left is the A/B/C
    rotation the register's shift column uses."""
    grid = [dt_time(h, m) for h in range(24) for m in (0, 15, 30, 45)]
    keep = []
    for s in cal:
        others = [o for o in cal if o is not s]
        if any(_covers(s, g) and not any(_covers(o, g) for o in others) for g in grid):
            keep.append(s)
    return keep or cal


def _shift_of(cal: list[dict], d: date, tm: dt_time) -> str:
    # The calendar version in force on d; before the calendar's first version
    # (it was entered on 18 Sep 2026), the earliest one.
    live = [s for s in cal if not (s["valid_from"] and s["valid_from"] > d) and not (s["valid_to"] and s["valid_to"] < d)]
    if not live:
        first = min((s["valid_from"] for s in cal if s["valid_from"]), default=None)
        live = [s for s in cal if s["valid_from"] == first] or cal
    for s in live:
        if _covers(s, tm):
            return s["code"]
    return ""


def _sap_records(pg: Session, f: date, t: date) -> list[dict]:
    from app.services.lcm import PLANT, WORK_CENTRE
    cal = [dict(r._mapping) for r in pg.execute(text(
        "SELECT code, start_time, end_time, crosses_midnight, valid_from, valid_to "
        "FROM minehub.shift_calendar WHERE location_id IS NULL ORDER BY start_time"))]
    cal = _rotating(cal)
    rows = pg.execute(text(f"""
        SELECT notification, desc_tech_object, malfunction_start, malfunction_start_time,
               malfunction_end, malfunction_end_time, description, coding_code_text
          FROM {_SAP_N}
         WHERE maintenance_plant = :p AND notification_type = 'M2' AND main_work_center = :w
           AND malfunction_start BETWEEN :f AND :t"""),
        {"p": PLANT, "w": WORK_CENTRE, "f": f, "t": t}).fetchall()
    # A notification still open is counted to the end of the window (or now),
    # the portal's rule for downtime (services/breakdown.py).
    cap = min(datetime.combine(t + timedelta(days=1), dt_time(0)), datetime.now())
    out = []
    for r in rows:
        st_t = _hhmmss(r.malfunction_start_time)
        start = datetime.combine(r.malfunction_start, st_t)
        end = datetime.combine(r.malfunction_end, _hhmmss(r.malfunction_end_time)) if r.malfunction_end else cap
        end = min(end, cap)
        cause = (r.coding_code_text or "").strip()
        out.append({
            "id": None, "notification_no": (r.notification or "").lstrip("0") or None,
            "equipment_desc": r.desc_tech_object, "breakdown_date": r.malfunction_start,
            "shift": _shift_of(cal, r.malfunction_start, st_t), "breakdown_start_time": st_t,
            "breakdown_duration_hr": round(max(0.0, (end - start).total_seconds() / 3600), 3),
            "total_cost": None, "breakdown_description": r.description, "immediate_action": None,
            "rca_category": cause.title() if cause else None, "rca_sub_category": None,
            "problem_who": None, "why1": "", "why1q": "", "_src": "sap",
        })
    return out


def _bd_records(fd: date, td: date) -> tuple[list[dict], dict]:
    """Breakdown events for [fd, td] and the window they describe."""
    from app import minehub_db
    win = {"from": None, "to": None, "extent_from": None, "extent_to": None,
           "clamped": False, "no_overlap": False, "empty": True, "sources": [],
           "register_unreadable": False}
    if minehub_db.SessionLocal is None:
        return [], win
    with minehub_db.SessionLocal() as pg:
        try:
            lo, hi = _reg_extent(pg)
        except DBAPIError:
            # The register (mpicc) is refused to this login -- production's
            # mines_app until migration 182 is applied. Read the whole period
            # from SAP instead of failing the section, and say so.
            pg.rollback()
            lo = hi = None
            win["register_unreadable"] = True
        win.update({"extent_from": lo, "extent_to": hi})
        recs: list[dict] = []
        spans: list[tuple[str, date, date]] = []
        if lo is not None and max(fd, lo) <= min(td, hi):
            spans.append(("register", max(fd, lo), min(td, hi)))
        # The parts of the period the register does not reach.
        if lo is None:
            spans.append(("sap", fd, td))
        else:
            if fd < lo:
                spans.append(("sap", fd, min(td, lo - timedelta(days=1))))
            if td > hi:
                spans.append(("sap", max(fd, hi + timedelta(days=1)), td))
        for src, a, b in spans:
            got = _reg_records(pg, a, b) if src == "register" else _sap_records(pg, a, b)
            got = [r for r in got if _f(r.get("breakdown_duration_hr")) > 0]
            recs += got
            win["sources"].append({"source": src, "from": a, "to": b, "n": len(got)})
    if recs:
        win.update({"from": min(s["from"] for s in win["sources"]), "to": max(s["to"] for s in win["sources"]),
                    "empty": False})
        win["clamped"] = (win["from"], win["to"]) != (fd, td)
    else:
        win["no_overlap"] = True
    return recs, win


def _breakdowns(db: Session, fd: date, td: date, cov: dict) -> dict:
    recs, w = _bd_records(fd, td)
    base = {"window": {k: (str(v) if isinstance(v, date) else v) for k, v in w.items() if k != "sources"}}
    base["window"]["sources"] = [{**s, "from": str(s["from"]), "to": str(s["to"])} for s in w["sources"]]
    if w.get("empty"):
        return {**base, "n": 0}
    f, t = w["from"], w["to"]
    n = len(recs)
    if n < 3:
        return {**base, "n": n}

    days = (t - f).days + 1
    hrs = np.array([_f(r["breakdown_duration_hr"]) for r in recs])
    total_h = float(hrs.sum())
    for r in recs:
        r["_fam"] = ww.family_of(r.get("breakdown_description"))
        r["_cause"] = (r.get("rca_category") or "Unrecorded").strip() or "Unrecorded"
        r["_shift"] = (r.get("shift") or "").strip().upper()

    # Descriptive statistics and normality
    ln = np.log(hrs)
    desc = {
        "n": n, "mean": _r(float(hrs.mean())), "median": _r(float(np.median(hrs))),
        "sd": _r(float(hrs.std(ddof=1))), "min": _r(float(hrs.min())), "max": _r(float(hrs.max())),
        "q1": _r(float(np.percentile(hrs, 25)), 3), "q3": _r(float(np.percentile(hrs, 75)), 3),
        "skew": _r(float(stats.skew(hrs)), 3),
        "kurtosis": _r(float(stats.kurtosis(hrs)), 3),
        "geo_mean": _r(float(np.exp(ln.mean()))), "ln_mu": _r(float(ln.mean()), 4),
        "ln_sd": _r(float(ln.std(ddof=1)), 4),
        "shapiro_p": float(stats.shapiro(hrs).pvalue), "shapiro_ln_p": float(stats.shapiro(ln).pvalue),
        "ad": _r(float(stats.anderson(hrs).statistic), 3), "ad_ln": _r(float(stats.anderson(ln).statistic), 3),
    }

    # Pareto by failure family; root causes
    fam_n, fam_h = Counter(), defaultdict(float)
    cause_n, cause_h, cause_c = Counter(), defaultdict(float), defaultdict(float)
    for r in recs:
        h = _f(r["breakdown_duration_hr"])
        fam_n[r["_fam"]] += 1
        fam_h[r["_fam"]] += h
        cause_n[r["_cause"]] += 1
        cause_h[r["_cause"]] += h
        cause_c[r["_cause"]] += _f(r.get("total_cost"))
    families = [{"name": k, "n": v, "hours": _r(fam_h[k], 1)} for k, v in fam_n.most_common()]
    causes = [{"name": k, "n": v, "hours": _r(cause_h[k], 1), "cost": _r(cause_c[k], 0)}
              for k, v in cause_n.most_common()]

    # Chi-square: breakdowns by shift — the shifts are the ones the register uses.
    shifts = sorted({r["_shift"] for r in recs if r["_shift"]})
    obs = [sum(1 for r in recs if r["_shift"] == s) for s in shifts]
    shift = {"labels": shifts, "observed": obs}
    if len(shifts) >= 2 and sum(obs) >= 3:
        cs = stats.chisquare(obs)
        shift.update({"expected": _r(sum(obs) / len(shifts), 1), "chi": _r(float(cs.statistic), 2),
                      "p": float(cs.pvalue), "df": len(shifts) - 1})

    # Root-cause groups for the tests: every recorded cause with enough events
    # to test, largest first. Smaller causes are reported as excluded, not
    # folded into another cause.
    cause_groups = [c["name"] for c in causes if c["n"] >= MIN_CAUSE_EVENTS and c["name"] != "Unrecorded"]
    excluded = [{"name": c["name"], "n": c["n"]} for c in causes if c["name"] not in cause_groups]

    # Chi-square: root cause x shift (independence)
    tab = [[sum(1 for r in recs if r["_cause"] == c and r["_shift"] == s) for s in shifts] for c in cause_groups]
    xtab: dict[str, Any] = {"rows": cause_groups, "cols": shifts, "table": tab, "excluded": excluded}
    keep = [i for i, row in enumerate(tab) if sum(row) > 0]
    cols_keep = [j for j in range(len(shifts)) if sum(tab[i][j] for i in keep) > 0]
    if len(keep) >= 2 and len(cols_keep) >= 2:
        sub = [[tab[i][j] for j in cols_keep] for i in keep]
        chi, p, dof, exp = stats.chi2_contingency(sub, correction=False)
        xtab.update({"chi": _r(float(chi), 2), "p": float(p), "dof": int(dof),
                     "min_expected": _r(float(np.min(exp)), 2)})

    # Histogram, unequal bins as in the reference
    bins = HIST_EDGES[:-1] + [max(float(HIST_EDGES[-1]), float(math.ceil(hrs.max())))]
    counts = [int(np.sum((hrs >= bins[i]) & ((hrs < bins[i + 1]) if i < len(bins) - 2 else (hrs <= bins[i + 1]))))
              for i in range(len(bins) - 1)]
    long_h = float(hrs[hrs > LONG_REPAIR_HRS].sum())

    # Weibull, 2-parameter MLE with location fixed at zero
    beta, _, eta = stats.weibull_min.fit(hrs, floc=0)
    srt = np.sort(hrs)
    F = (np.arange(1, n + 1) - 0.3) / (n + 0.4)
    weibull = {"beta": _r(float(beta), 4), "eta": _r(float(eta), 3),
               "mttr": _r(float(eta * math.gamma(1 + 1 / beta)), 2),
               "points": [[_r(float(math.log(v)), 4), _r(float(math.log(-math.log(1 - p))), 4)]
                          for v, p in zip(srt, F)]}

    # Kruskal-Wallis: downtime by root cause
    groups = {c: np.array([_f(r["breakdown_duration_hr"]) for r in recs if r["_cause"] == c]) for c in cause_groups}
    kw: dict[str, Any] = {"box": {k: _five(v) for k, v in groups.items()},
                          "n": {k: int(len(v)) for k, v in groups.items()}, "excluded": excluded}
    if len(groups) >= 2:
        h, p = stats.kruskal(*groups.values())
        kw.update({"H": _r(float(h), 3), "p": float(p)})

    # FMEA on failure families (Other excluded: it is not one mode)
    months = max(1.0, round(days / DAYS_PER_MONTH, 1))
    fmea = []
    for fm in [x for x in families if x["name"] != "Other"][:9]:
        avg = fm["hours"] / fm["n"]
        rate = fm["n"] / months
        S = _band(avg, SEVERITY_BANDS)
        O = _band(rate, OCCURRENCE_BANDS, at_least=True)
        mine = [r for r in recs if r["_fam"] == fm["name"]]
        dom = Counter(r["_cause"] for r in mine).most_common(1)[0][0]
        D = DETECT.get(dom, DETECT_DEFAULT)
        # What the register itself records for this mode: the most frequent
        # sub-cause and the most frequent immediate action taken.
        sub = Counter((r.get("rca_sub_category") or "").strip() for r in mine if (r.get("rca_sub_category") or "").strip())
        act = Counter((r.get("immediate_action") or "").strip() for r in mine if (r.get("immediate_action") or "").strip())
        top_sub = sub.most_common(1)[0][0] if sub else None
        top_act = act.most_common(1)[0][0] if act else None
        fmea.append({"mode": fm["name"], "n": fm["n"], "hours": fm["hours"], "S": S, "O": O, "D": D,
                     "rpn": S * O * D, "cause": dom, "sub_cause": top_sub,
                     # The register often repeats the sub-cause in the action
                     # field; show it once.
                     "action": top_act if top_act and top_act != top_sub else None,
                     "action_n": act.most_common(1)[0][1] if act else 0})
    fmea.sort(key=lambda x: -x["rpn"])

    # c-chart: breakdowns per day; run chart: downtime hours per day
    spine = [f + timedelta(days=i) for i in range(days)]
    per_day = Counter(r["breakdown_date"] for r in recs)
    h_day = defaultdict(float)
    for r in recs:
        h_day[r["breakdown_date"]] += _f(r["breakdown_duration_hr"])
    c = [per_day.get(d, 0) for d in spine]
    cbar = float(np.mean(c))
    c_ucl, c_lcl = cbar + 3 * math.sqrt(cbar), max(0.0, cbar - 3 * math.sqrt(cbar))
    dh = [_r(h_day.get(d, 0.0), 1) for d in spine]
    med = float(np.median(dh))
    runs, prev = 0, None
    for v in dh:
        if v == med:
            continue
        side = v > med
        if side != prev:
            runs += 1
            prev = side

    # u-chart: breakdowns per 100 operating hours, by machine.
    #
    # u-bar is the WHOLE fleet's rate: every machine with at least a day of
    # telematics hours, including those that never broke down. The reference
    # report took it from only its twelve worst machines, which inflates the
    # centre line and hides machines that really are beyond their limit.
    # The Technoton engine hours live in minehub (PostgreSQL) since 17 Nov
    # 2026, so they are read on a minehub session, as the Why-Why screen does.
    from app import minehub_db
    if minehub_db.SessionLocal is None:
        eng = {}
    else:
        with minehub_db.SessionLocal() as mh:
            eng = ww._engine_hours(mh, f, t)
    m_n = Counter(ww._machine_key(r.get("equipment_desc")) for r in recs)
    rows = [(m, m_n.get(m, 0), h) for m, h in eng.items() if h >= MIN_UCHART_HOURS]
    u_rows, ubar = [], None
    if rows:
        ubar = sum(k for _, k, _ in rows) / sum(h for _, _, h in rows) * 100
        for m, k, h in rows:
            nn = h / 100
            u_rows.append({"machine": m, "n": k, "hours": _r(h, 1), "u": _r(k / nn, 2),
                           "ucl": _r(ubar + 3 * math.sqrt(ubar / nn), 2),
                           "lcl": _r(max(0.0, ubar - 3 * math.sqrt(ubar / nn)), 2),
                           "mtbf": _r(h / k, 1) if k else None})
        u_rows.sort(key=lambda x: (-x["u"], x["machine"]))

    return {
        **base, "n": n, "hours": _r(total_h, 1),
        "cost": _r(sum(_f(r.get("total_cost")) for r in recs), 0),
        "from": str(f), "to": str(t), "days": days,
        "desc": desc, "completeness": _completeness(recs, cov),
        "families": families, "causes": causes, "shift": shift, "xtab": xtab,
        "hist": {"bins": bins, "counts": counts, "le5_pct": _r(float(np.mean(hrs <= 5)) * 100, 0),
                 "over50_n": int(np.sum(hrs > LONG_REPAIR_HRS)), "over50_share": _r(long_h / total_h * 100, 0)},
        "weibull": weibull, "kw": kw, "fmea": fmea,
        "cchart": {"days": [str(d) for d in spine], "c": c, "cbar": _r(cbar, 3), "ucl": _r(c_ucl, 3),
                   "lcl": _r(c_lcl, 3), "signals": control_rules(c, cbar, c_ucl, c_lcl)},
        "run": {"hours": dh, "median": _r(med, 1), "runs": runs, "expected": _r(days / 2 + 1, 0)},
        "uchart": {"rows": u_rows, "ubar": _r(ubar, 3),
                   "signals": [r["machine"] for r in u_rows if r["u"] > r["ucl"]]},
    }


# ── Targets, CTQs and guard-rails, all from portal tables ───────────────────
def _num_target(text_: str | None) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", text_ or "")
    return float(m.group()) if m else None


def _targets(db: Session, fd: date, td: date, kpis: list[dict], msa: dict | None,
             oee: dict | None, plant: dict | None) -> dict:
    sop = src.sop_targets(db, (plant or {}).get("code"), td)
    kpi_t = src.mines_kpi_targets(db)
    gp = {g["grade"]: g for g in src.grade_plan(db, fd, td)}
    cobp = src.cob_grade_plan(db, fd, td)
    cobs = cob_svc.get_cob_summary(db, fd, td)
    grade_act = (msa or {}).get("grade_means") or {}
    pairs = (msa or {}).get("pairs") or []
    k = {x["key"]: x for x in kpis}

    def sop_row(name: str) -> dict | None:
        return next((s for s in sop if (s["name"] or "").lower() == name.lower()), None)

    def kpi_target(*words: str) -> float | None:
        hit = next((t for t in kpi_t if all(w.lower() in t["name"].lower() for w in words)), None)
        return hit["target"] if hit else None

    def status(actual, lo=None, hi=None):
        if actual is None or (lo is None and hi is None):
            return "no target" if (lo is None and hi is None) else "no actual"
        return "on target" if (lo is None or actual >= lo) and (hi is None or actual <= hi) else "off target"

    ctq = []

    def add(driver, measure, target_text, actual, unit, lo, hi, source, actual_text=None):
        ctq.append({"driver": driver, "measure": measure, "target": target_text,
                    "actual": _r(actual, 3) if isinstance(actual, (int, float)) else actual,
                    "actual_text": actual_text, "unit": unit, "status": status(actual, lo, hi), "source": source})

    for key in ("ore", "despatch"):
        if key in k:
            add("Volume", f"{k[key]['label']} attainment", "≥ 100% of plan", k[key]["attainment"], "%",
                PLAN_PCT, None, "Daily plan (IMOS) vs SAP actual")
    for g in ("HG", "MG", "LG"):
        if g in gp and gp[g]["cr2o3_min"] is not None:
            add("Chemistry", f"{g} Cr₂O₃ (despatched)", f"≥ {gp[g]['cr2o3_min']}% (monthly plan)",
                (grade_act.get(g) or {}).get("cr2o3"), "%", gp[g]["cr2o3_min"], None,
                "Excavation Plan (minehub) · assay from monthly plan · quality end-to-end")
        if g in gp and gp[g]["crfe_plan"] is not None:
            add("Chemistry", f"{g} Cr:Fe (despatched)", f"≈ {gp[g]['crfe_plan']} (monthly plan)",
                (grade_act.get(g) or {}).get("cr_fe"), "", None, None,
                "Excavation Plan (minehub) · assay from monthly plan · quality end-to-end")
    bias_t = kpi_target("mines", "plant", "cr2o3")
    if pairs and pairs[0].get("bias") is not None:
        add("Measurement", "Mines − plant Cr₂O₃ bias", f"|bias| ≤ {bias_t}" if bias_t is not None else None,
            abs(pairs[0]["bias"]), "%", None, bias_t, "mines_kpi_master target · quality end-to-end",
            actual_text=f"{pairs[0]['bias']:+.2f}")
    bdt = sop_row("Breakdown Time %")
    if bdt:
        fleet_bd = (oee or {}).get("fleet", {}).get("bd_time_pct")
        add("Equipment", "Excavator breakdown time %", bdt["target"], fleet_bd, "%", bdt["lower"], bdt["upper"],
            "sop_kpi_master (TPM) · OEE breakdown hours")
    for name in ("PM Compliance %", "Mean Time Between Failures (MTBF)", "Mean Time To Repair (MTTR)"):
        s = sop_row(name)
        if s:
            add("Equipment", name, s["target"], s["actual_value"], "", s["lower"], s["upper"],
                f"sop_kpi_master / sop_kpi_actual ({s['as_of'] or 'no actual'})", actual_text=s["actual"])
    if cobp:
        if "cob" in k:
            add("COB feed", "COB feed quantity", f"≥ {fmt_num(cobp['feed_qty_plan'])} MT (plan)",
                _f(cobs.get("mtd_feed_actual")), "MT", cobp["feed_qty_plan"], None, "mines_cobp_plan · SAP plant 1210")
        if cobp["feed_cr2o3_plan"] is not None:
            add("COB feed", "COB feed Cr₂O₃", f"≥ {cobp['feed_cr2o3_plan']}% (plan)",
                cobs.get("avg_input_cr2o3"), "%", cobp["feed_cr2o3_plan"], None, "mines_cobp_plan · SAP quality")
        if cobp["conc_cr2o3_plan"] is not None:
            add("COB feed", "Concentrate Cr₂O₃", f"≥ {cobp['conc_cr2o3_plan']}% (plan)",
                cobs.get("avg_output_cr2o3"), "%", cobp["conc_cr2o3_plan"], None, "mines_cobp_plan · SAP quality")

    return {"ctq": ctq, "sop": sop, "mines_kpi": kpi_t, "grade_plan": list(gp.values()), "cob_plan": cobp,
            "cob_actual": {"feed_qty": cobs.get("mtd_feed_actual"), "feed_plan": cobs.get("mtd_feed_plan"),
                           "feed_cr2o3": cobs.get("avg_input_cr2o3"), "conc_cr2o3": cobs.get("avg_output_cr2o3")},
            "bd_time_target": (bdt or {}).get("upper"), "plant": plant}


def fmt_num(v) -> str:
    return f"{v:,.0f}" if isinstance(v, (int, float)) else "—"


def _context(db: Session, fd: date, td: date, kpis: list[dict], daily: list[dict],
             msa: dict | None, plant: dict | None) -> dict:
    """Charter team, SIPOC, rainfall vs attainment, safety and the tipper fleet."""
    rain = src.daily_rainfall(fd, td)
    pairs = [(rain[d["date"]], d["attainment"]) for d in daily if d["date"] in rain]
    rain_corr = None
    if len(pairs) >= 5 and len({p[0] for p in pairs}) > 1:
        rho, p = stats.spearmanr([p[0] for p in pairs], [p[1] for p in pairs])
        rain_corr = {"rho": _r(float(rho), 3), "p": float(p), "n": len(pairs)}
    return {
        "roles": src.accountable_roles(fd),
        "sipoc": src.sipoc(db, (msa or {}).get("destinations") or [], kpis),
        "rain": {"total_mm": _r(sum(rain.values()), 1), "days_with_rain": sum(1 for v in rain.values() if v > 0),
                 "days": len(rain), "corr_with_attainment": rain_corr,
                 "daily": [{"date": d, "mm": rain[d]} for d in sorted(rain)]},
        "safety": src.safety_observations(db, (plant or {}).get("code"), fd, td),
    }


# ── entry point ──────────────────────────────────────────────────────────────
def _section(fn, *args):
    """One failing source must not blank the whole page."""
    try:
        return fn(*args), None
    except Exception as exc:  # noqa: BLE001 — reported to the page, not swallowed
        return None, f"{fn.__name__.strip('_')}: {exc}"


# The sections read different sources and do not depend on one another (except
# where noted below), so they run side by side. Each worker opens its own MySQL
# session — a Session is not thread-safe — so this page holds at most this many
# connections at once on the shared server, well inside the pool's ceiling.
_WORKERS = 4

# One computation per period at a time: a refresh that fires the same request
# several times waits for the first instead of repeating the work.
_KEY_LOCKS: dict[tuple, threading.Lock] = {}
_KEY_LOCKS_GUARD = threading.Lock()


def _in_session(fn, *args):
    """Run a section on its own MySQL session (passed as the first argument)."""
    with SessionLocal() as own:
        return _section(fn, own, *args)


def _copq_then_breakdowns_job(fd: date, td: date):
    with SessionLocal() as own:
        return _copq_then_breakdowns(own, fd, td)


def _copq_then_breakdowns(own: Session, fd: date, td: date):
    """Breakdowns use the LCM coverage, so they follow COPQ on the same worker."""
    lcm_part, err = _section(_copq, own, fd, td)
    bd, bd_err = _section(_breakdowns, own, fd, td, (lcm_part[0] if lcm_part else None) or {})
    return (lcm_part, err), (bd, bd_err)


def get_six_sigma(db: Session, fd: date, td: date, plant: str | None = None) -> dict:
    key = (fd, td, plant)
    with _KEY_LOCKS_GUARD:
        lock = _KEY_LOCKS.setdefault(key, threading.Lock())
    with lock:
        hit = _CACHE.get(key)
        if hit and time.monotonic() - hit[0] < _CACHE_SECONDS:
            return hit[1]
        return _compute(fd, td, plant, key)


def _compute(fd: date, td: date, plant: str | None, key: tuple) -> dict:
    errors: list[str] = []

    def take(res):
        val, err = res
        if err:
            errors.append(err)
        return val

    with ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="six-sigma") as pool:
        # Longest chain first, then what the targets and context depend on.
        f_chain = pool.submit(lambda: _copq_then_breakdowns_job(fd, td))
        f_kpis = pool.submit(_in_session, _kpis, fd, td)
        f_msa = pool.submit(_in_session, _msa, fd, td)
        f_mines = pool.submit(_section, src.mines_plant)
        f_oee = pool.submit(_in_session, _oee, fd, td)
        f_daily = pool.submit(_in_session, _daily, fd, td)
        f_plant = pool.submit(_in_session, _plant_cr, fd, td, plant)
        f_tip = pool.submit(_in_session, src.tipper_fleet, fd, td)
        f_hist = pool.submit(_in_session, _monthly_history, td)

        mines = take(f_mines.result())
        kpis = take(f_kpis.result()) or []
        msa = take(f_msa.result())
        oee = take(f_oee.result())
        daily = take(f_daily.result()) or []
        f_targets = pool.submit(_in_session, _targets, fd, td, kpis, msa, oee, mines)
        f_context = pool.submit(_in_session, _context, fd, td, kpis, daily, msa, mines)

        lcm_res, bd_res = f_chain.result()
        lcm_part = take(lcm_res)
        copq, heads, sim = lcm_part if lcm_part else (None, [], None)
        bd = take(bd_res)
        plant_cr = take(f_plant.result())
        targets = take(f_targets.result())
        context = take(f_context.result())
        tippers = take(f_tip.result())
        history = take(f_hist.result()) or []
    goal, goal_err = _section(_goal, fd, td, kpis, copq, history)
    if goal_err:
        errors.append(goal_err)

    out = {
        "from_date": str(fd), "to_date": str(td),
        # Method definitions only; every business target is in `targets`.
        "config": {"plan_pct": PLAN_PCT, "sigma_shift": SIGMA_SHIFT, "sigma_cap": SIGMA_CAP,
                   "min_cause_events": MIN_CAUSE_EVENTS, "min_uchart_hours": MIN_UCHART_HOURS,
                   # Shown in the page's calculation reference, so it can never
                   # describe a constant the server is not using.
                   "d2": D2, "e2": E2, "d4": D4,
                   "severity_bands": [[None if math.isinf(e) else e, s_] for e, s_ in SEVERITY_BANDS],
                   "occurrence_bands": OCCURRENCE_BANDS, "days_per_month": DAYS_PER_MONTH,
                   "detect": DETECT, "detect_default": DETECT_DEFAULT,
                   "hist_edges": HIST_EDGES, "long_repair_hrs": LONG_REPAIR_HRS,
                   "min_plant_days": MIN_PLANT_DAYS,
                   "goal_history_months": GOAL_HISTORY_MONTHS, "goal_month_coverage": GOAL_MONTH_COVERAGE,
                   "goal_gap_close": GOAL_GAP_CLOSE, "goal_loss_cut": GOAL_LOSS_CUT,
                   "goal_months_ahead": GOAL_MONTHS_AHEAD, "goal_sustain_months": GOAL_SUSTAIN_MONTHS},
        "mines_plant": mines,
        "kpis": kpis, "daily": daily, "copq": copq, "loss_heads": heads,
        "simulator": sim, "oee": oee, "msa": (msa or {}).get("pairs") or [], "plant_cr": plant_cr,
        "breakdowns": bd, "targets": targets, "context": context, "tippers": tippers,
        "goal": goal,
        "errors": errors,
    }
    if not errors:
        _CACHE[key] = (time.monotonic(), out)
    return out
